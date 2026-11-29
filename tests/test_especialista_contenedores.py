"""Contrato del inventario, fallos y publicacion con las otras incidencias."""
import copy
import hashlib
import tempfile
from pathlib import Path
import base64
import io
import json
import sys
import unittest
from unittest.mock import patch
from PIL import Image
import especialista_contenedores as E
import verificador as V


def respuesta(tipos=None, uncertain=False):
    return {'model': E.MODELO, 'choices': [{'finish_reason': 'stop', 'message': {
        'content': json.dumps({'types': tipos or [], 'uncertain': uncertain, 'evidence': 'Visible'})}}],
        'usage': {'cost': .004}}


class Inventario(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(E, 'MODELO', 'prueba/inventario'))

    def test_los_lectores_reciben_la_misma_imagen_con_o_sin_comentario_jpeg(self):
        nota = b'Nota privada de prueba'
        base = Image.new('RGB', (160, 120), 'green')
        archivo = io.BytesIO()
        base.save(archivo, format='JPEG', comment=nota)
        with Image.open(archivo) as original:
            limpia = original.copy()
            limpia.info.pop('comment')
            for codificar in (V._imagen_data_url, E._imagen_url):
                with self.subTest(lector=codificar.__module__):
                    self.assertEqual(codificar(original), codificar(limpia))
            self.assertEqual(original.info['comment'], nota)

    def test_vistas_mantienen_foto_completa_y_ejemplos_sin_mutar_original(self):
        foto = io.BytesIO(); Image.new('RGB', (100, 200), 'red').save(foto, format='JPEG')
        raw = foto.getvalue()
        # La lógica de vistas no depende del contenido de ejemplos privados.
        plantilla = json.dumps({'model': 'prueba/plantilla', 'messages': [
            {'role': 'system', 'content': 'Inventario sintético'},
            {'role': 'user', 'content': [
                {'type': 'text', 'text': 'Ejemplo sintético'},
                E._imagen_url(Image.new('RGB', (10, 10), 'blue')),
                {'type': 'text', 'text': 'Foto a evaluar'},
                E._imagen_url(Image.new('RGB', (10, 10), 'white'))]}]}).encode()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'plantilla.json'
            path.write_bytes(plantilla)
            with patch.object(E, 'PLANTILLA', path), patch.object(
                    E, 'PLANTILLA_SHA256', hashlib.sha256(plantilla).hexdigest()):
                anterior = E.solicitud(raw, vistas=False)
                nueva = E.solicitud(raw)
        self.assertEqual((anterior['model'], nueva['model']), (E.MODELO, E.MODELO))
        a, b = anterior['messages'][1]['content'], nueva['messages'][1]['content']
        self.assertEqual(b[:-10], a[:-2])
        self.assertEqual(b[-9], a[-1])
        self.assertEqual(len(b), len(a)+8)
        self.assertIn('UNA MISMA FOTO', b[-10]['text'])
        for entrada in b[-8:][1::2]:
            imagen = Image.open(io.BytesIO(base64.b64decode(entrada['image_url']['url'].split(',')[1])))
            self.assertEqual(imagen.size, (60, 120))
        self.assertEqual(foto.getvalue(), raw)

    def test_inventario_incompleto_conserva_observaciones_sin_confirmarlas(self):
        original = {'problemas': [{'key': 'contenedor_desbordado'}],
                    'elementos_detectados': [{'key': E.TIPOS[0]}], 'posibles': [], 'en_duda': [],
                    'modelos': [{'modelo': m, 'ok': True, 'categorias': [
                        {'key': E.TIPOS[0]}, {'key': E.TIPOS[1], 'anulada_por': 'revision'}]}
                        for m in ['a', 'a', 'b']]}
        antes = copy.deepcopy(original)
        r = E.aplicar(original, E.revision(), {})
        self.assertEqual(r['contenedores']['estado'], 'revision')
        self.assertIsNone(r['contenedores']['tipos'])
        self.assertEqual(r['elementos_detectados'], [])
        self.assertEqual(r['contenedores']['observaciones_tipos'], [
            {'key': E.TIPOS[0], 'fuentes': 2, 'estado': 'pendiente_de_inventario'}])
        self.assertEqual(r['problemas'], original['problemas'])
        self.assertEqual(original, antes)

    def test_inventarios_y_incertidumbre(self):
        for tipos in ([], [E.TIPOS[0]], [E.TIPOS[0], E.TIPOS[2]]):
            self.assertEqual(E.interpretar(respuesta(tipos))['tipos'], tipos)
        self.assertEqual(E.interpretar(respuesta(uncertain=True)), E.revision())

    def test_observaciones_en_revision_conservan_reclamos(self):
        original = {
            'problemas': [{'key': k, 'gravedad': 3} for k in
                          ['reparacion_contenedor', 'contenedor_desbordado', 'vaciado_contenedor']],
            'elementos_detectados': [{'key': E.TIPOS[0]}],
            'modelos': [
                {'modelo': 'a', 'ok': True, 'categorias': [{'key': k} for k in E.TIPOS[:2]]},
                {'modelo': 'b', 'ok': True, 'categorias': [{'key': E.TIPOS[1]}]},
                {'modelo': 'c', 'ok': False, 'categorias': [{'key': E.TIPOS[2]}]},
            ],
        }
        antes = copy.deepcopy(original)
        for inventario in [E.revision(), E.revision(fallo=True), None,
                           {'estado': 'confirmado', 'tipos': []}]:
            with self.subTest(inventario=inventario):
                salida = E.aplicar(original, inventario, {})
                self.assertEqual(salida['contenedores']['estado'], 'revision')
                self.assertIsNone(salida['contenedores']['tipos'])
                if inventario and inventario.get('estado') == 'confirmado':
                    self.assertIn('resultados contradictorios', salida['contenedores']['motivo'])
                self.assertEqual(salida['contenedores']['observaciones_tipos'], [
                    {'key': E.TIPOS[0], 'fuentes': 1, 'estado': 'pendiente_de_inventario'},
                    {'key': E.TIPOS[1], 'fuentes': 2, 'estado': 'pendiente_de_inventario'},
                ])
                self.assertEqual(salida['elementos_detectados'], [])
                self.assertEqual(salida['problemas'], antes['problemas'])
                self.assertEqual(original, antes)

    def test_sin_observaciones_no_equivale_a_ausencia(self):
        original = {'problemas': [{'key': 'retiro_muebles'}], 'modelos': []}
        incierto = E.aplicar(original, E.revision(), {})
        vacio = E.aplicar(original, {'estado': 'confirmado', 'tipos': []}, {})
        self.assertEqual(incierto['contenedores']['observaciones_tipos'], [])
        self.assertIsNone(incierto['contenedores']['tipos'])
        self.assertEqual(incierto['contenedores']['estado'], 'revision')
        self.assertEqual(vacio['contenedores']['tipos'], [])
        self.assertEqual(vacio['contenedores']['estado'], 'confirmado')
        self.assertNotIn('observaciones_tipos', vacio['contenedores'])
        self.assertEqual(incierto['problemas'], vacio['problemas'])

    def test_invalidos(self):
        for data in (None, {}, {'model': 'wrong'}, respuesta(['wrong']), respuesta([E.TIPOS[0]]*2)):
            self.assertEqual(E.interpretar(data), E.revision(fallo=True))
        for field,value in [('finish_reason','length')]:
            data=respuesta();data['choices'][0][field]=value
            self.assertTrue(E.interpretar(data)['fallo'])
        data=respuesta();data['choices'][0]['message']['content']='{"types":[],"types":[],"uncertain":false,"evidence":""}'
        self.assertTrue(E.interpretar(data)['fallo'])

    def test_otra_incidencia_y_foto_no_corresponde(self):
        original={'problemas':[{'key':'retiro_escombros','nombre':'Escombros'},{'key':'retiro_muebles','nombre':'Muebles'}],'foto_valida':False,
                  'elementos_detectados':[{'key':E.TIPOS[1]}],
                  'posibles':[{'key':E.TIPOS[1]},{'key':'retiro_muebles'}],
                  'en_duda':[E.TIPOS[1],'barrido'],
                  'descripcion':'Hay bolsas y un contenedor de húmedos, carga lateral junto a muebles.'}
        before=copy.deepcopy(original)
        out=E.aplicar(original,E.interpretar(respuesta([E.TIPOS[0]])),{k:{'nombre':k} for k in E.TIPOS})
        self.assertEqual(out['problemas'],before['problemas']);self.assertEqual(original,before)
        self.assertEqual([x['key'] for x in out['elementos_detectados']],[E.TIPOS[0]])
        self.assertEqual(out['en_duda'],['barrido']);self.assertEqual(out['posibles'],[{'key':'retiro_muebles'}])
        self.assertIn('Escombros',out['descripcion']);self.assertIn('Muebles',out['descripcion']);self.assertNotIn('lateral',out['descripcion'])
        out=E.aplicar(original,E.revision(),{k:{'nombre':k} for k in E.TIPOS})
        self.assertIsNone(out['contenedores']['tipos']);self.assertEqual(out['elementos_detectados'],[])

    def test_descripciones_contradictorias(self):
        categorias={k:{'nombre':k} for k in E.TIPOS}
        for texto in ['No se observa ningún contenedor en la imagen. Hay bolsas de basura en la vereda.',
                      'Hay un contenedor verde para residuos secos y escombros.']:
            base={'problemas':[{'key':'retiro_escombros','nombre':'Escombros'}], 'descripcion':texto}
            out=E.aplicar(base,E.interpretar(respuesta([E.TIPOS[2]])),categorias)
            self.assertNotIn('ningún contenedor',out['descripcion']);self.assertNotIn('residuos secos',out['descripcion'])
            self.assertIn('Escombros',out['descripcion']);self.assertIn(E.TIPOS[2],out['descripcion'])
            for result in [E.revision(),E.interpretar(respuesta())]:
                out=E.aplicar(base,result,categorias)
                self.assertNotIn('Hay un contenedor',out['descripcion'])
        base={'problemas':[{'key':'reparacion_contenedor','nombre':'Reparacion'}]}
        out=E.aplicar(base,E.interpretar(respuesta()),categorias)
        self.assertEqual(out['contenedores']['estado'],'revision');self.assertIsNone(out['contenedores']['tipos'])
        self.assertEqual(out['problemas'],base['problemas'])

    def test_http_un_intento_y_costo(self):
        b=io.BytesIO();Image.new('RGB',(20,20)).save(b,format='JPEG')
        payload={'model':E.MODELO,'messages':[],'reasoning':{'effort':'medium'},'max_tokens':3000}
        with patch.object(E,'solicitud',return_value=payload),patch.object(V,'_pedir_http',return_value=respuesta([E.TIPOS[2]])) as http:
            V.costo_reset();result=V.verificar_contenedores(b.getvalue());self.assertEqual(result['tipos'],[E.TIPOS[2]])
            self.assertEqual(V.costo_total(),.004);self.assertEqual(http.call_count,1)
            self.assertEqual(json.loads(http.call_args.args[0].data),payload)
        with patch.object(E,'solicitud',return_value=payload),patch.object(V,'_pedir_http',side_effect=TimeoutError) as http:
            self.assertTrue(V.verificar_contenedores(b.getvalue())['fallo']);self.assertEqual(http.call_count,1)

    @unittest.skipUnless('servidor' in sys.modules,'Ejecutar mediante pruebas.py para usar el servidor sin pesos')
    def test_procesar_publica_y_cache(self):
        import servidor as S
        b=io.BytesIO();Image.new('RGB',(20,20)).save(b,format='JPEG')
        local={'predichas':[],'probabilidades':[],'gravedad':{}}
        veri={'activa':True,'confirmadas':[{'key':'retiro_muebles','nombre':'Muebles','gravedad':2,'fuentes':['v1','v2']}],
              'en_duda':[],'categorias_contexto':[],'descripcion':'Hay muebles.', 'verificadores':[]}
        for result in [E.interpretar(respuesta([E.TIPOS[0],E.TIPOS[2]])),E.interpretar(respuesta()),E.revision(),E.revision(fallo=True)]:
            with patch.object(S,'CONTENEDORES_ESPECIALISTA',True),patch.object(V,'disponible',return_value=True),patch.object(S,'_hay_cuota',return_value=True),patch.object(S,'clasificar_local',return_value=local),patch.object(V,'verificar',return_value=copy.deepcopy(veri)),patch.object(V,'verificar_contenedores',return_value=result),patch.object(S,'_calidad_segura',return_value=None):
                internal=S.procesar(b.getvalue(),'','auto');public=S._publica(internal)
                self.assertEqual(public['contenedores']['tipos'],result['tipos'])
                self.assertEqual(public['problemas'][0]['key'],'retiro_muebles')
                self.assertEqual(public['descripcion'],'Hay muebles.')
                self.assertEqual(S._cacheable(internal),not result['fallo'])
        with patch.object(S,'CONTENEDORES_ESPECIALISTA',True),patch.object(V,'disponible',return_value=True),patch.object(S,'clasificar_local',return_value=local),patch.object(V,'verificar_contenedores') as request,patch.object(S,'_calidad_segura',return_value=None):
            internal=S.procesar(b.getvalue(),'','0');self.assertNotIn('contenedores',S._publica(internal));request.assert_not_called()
