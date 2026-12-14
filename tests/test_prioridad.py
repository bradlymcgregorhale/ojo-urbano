"""Prioridad separada de detección y del orden de las categorías."""
import copy
import unittest
import prioridad as P


class PrioridadTest(unittest.TestCase):
    def test_la_comparacion_de_carga_solo_ordena_los_dos_retiros_en_prueba(self):
        lector = {'ok': True, 'modelo': 't/decision', 'prioridad_carga': 'retiro_escombros'}
        problemas = [{'key': 'recoleccion'}, {'key': 'retiro_escombros'}]
        base = {'modo': 'prueba', 'analisis_estado': 'completo', 'problemas': problemas}
        for cambio, lectores, esperado in (
            ({}, [lector], 'retiro_escombros'),
            ({}, [dict(lector, prioridad_carga='recoleccion')], 'recoleccion'),
            ({}, [dict(lector, prioridad_carga='barrido')], None),
            ({}, [dict(lector, ok=False)], None),
            ({'analisis_estado': 'parcial'}, [lector], None),
            ({'modo': 'alto'}, [lector], None),
            ({'contexto_visual': {'suficiente': False}}, [lector], None),
            ({'problemas': problemas + [{'key': 'retiro_poda'}]}, [lector], None),
        ):
            with self.subTest(cambio=cambio, lectores=lectores):
                resultado = P.seleccionar(base | cambio, lectores)
                self.assertEqual(resultado['key'], esperado)
                if esperado:
                    self.assertEqual(resultado['criterio'], 'escena')

    def test_prueba_propone_solo_los_pedidos_confirmados_si_son_varios(self):
        retiro, vereda = 'retiro_muebles', 'reparacion_vereda'
        base = {'modo': 'prueba', 'analisis_estado': 'completo', 'foto_valida': True}
        for respaldo in ('compatible', 'contradice', 'neutral'):
            with self.subTest(respaldo=respaldo):
                claves = [retiro, vereda] if respaldo == 'compatible' else [vereda]
                publica = dict(base, problemas=[{'key': k} for k in [*claves, 'barrido']],
                               categorias_contexto=[{'key': retiro, 'respaldo_visual': respaldo},
                                                    {'key': vereda, 'respaldo_visual': 'compatible'}])
                propuesta = P.proponer_solicitudes(publica)
                self.assertEqual(propuesta['criterio'], 'pedidos_explicitos')
                self.assertEqual(propuesta['servicios'], claves)
                self.assertIn('barrido', propuesta['candidatos'])
                parcial = P.proponer_solicitudes(dict(publica, analisis_estado='parcial'))
                self.assertNotIn('criterio', parcial)
                sin_contexto = P.proponer_solicitudes(dict(publica, contexto_visual={'suficiente': False}))
                self.assertEqual(sin_contexto['estado'], 'requiere_contexto')
                self.assertEqual(sin_contexto['servicios'], [])

    def test_una_revision_de_ramas_pendiente_no_oculta_dos_pedidos_independientes(self):
        pedidos = ['retiro_muebles', 'reparacion_vereda']
        foto = {'modo': 'prueba', 'analisis_estado': 'parcial', 'foto_valida': True,
                'analisis_limitaciones': ['etapa_fallida', 'solo_revision_ramas_pendiente'],
                'problemas': [{'key': k} for k in (*pedidos, 'retiro_poda', 'obstruccion')],
                'categorias_contexto': [{'key': k, 'respaldo_visual': 'compatible'} for k in pedidos]}
        self.assertEqual(P.proponer_solicitudes(foto)['servicios'], pedidos)
        for depende in ('obstruccion', 'retiro_poda', 'problemas_arbolado'):
            with self.subTest(depende=depende):
                contexto = [*foto['categorias_contexto'], {'key': depende, 'respaldo_visual': 'compatible'}]
                self.assertNotIn('criterio', P.proponer_solicitudes(dict(foto, categorias_contexto=contexto)))

    def test_pedido_de_retiro_no_suma_basura_por_una_lectura_parcial(self):
        for estado in ('completo', 'parcial'):
            publica = {'modo': 'prueba', 'analisis_estado': estado, 'foto_valida': True,
                       'problemas': [{'key': 'retiro_muebles'}, {'key': 'recoleccion'}],
                       'categorias_contexto': [{'key': 'retiro_muebles', 'respaldo_visual': 'compatible'}]}
            with self.subTest(estado=estado):
                self.assertEqual(P.proponer_solicitudes(publica)['servicios'], ['retiro_muebles'])
                publica.update(foto_valida=None, foto_valida_estado='sin_opinion',
                               categorias_contexto=[{'key': 'reparacion_vereda', 'respaldo_visual': 'neutral'}])
                self.assertEqual(P.proponer_solicitudes(publica)['servicios'], [])

    def test_prueba_deja_pendientes_varios_pedidos_sin_hallazgos_que_los_respalden(self):
        retiro, vereda = 'retiro_muebles', 'reparacion_vereda'
        for hallazgos in ([], [{'key': 'barrido'}]):
            for respaldo in ('neutral', 'compatible'):
                with self.subTest(hallazgos=hallazgos, respaldo=respaldo):
                    corresponde = respaldo == 'compatible'
                    publica = {'modo': 'prueba', 'analisis_estado': 'completo', 'problemas': hallazgos,
                               'foto_valida': True if corresponde else None,
                               'foto_valida_estado': 'corresponde' if corresponde else 'sin_opinion',
                               'categorias_contexto': [{'key': retiro, 'respaldo_visual': 'neutral'},
                                                       {'key': vereda, 'respaldo_visual': respaldo}]}
                    propuesta = P.proponer_solicitudes(publica)
                    self.assertEqual(propuesta['criterio'], 'pedidos_explicitos')
                    self.assertEqual(propuesta['estado'], 'pendiente')
                    self.assertEqual(propuesta['servicios'], [])
                    self.assertEqual(propuesta['candidatos'], [h['key'] for h in hallazgos])

    def test_la_duda_entre_barrido_y_recoleccion_no_quita_otro_pedido(self):
        barrido, recoleccion, cordon = 'barrido', 'recoleccion', 'reparacion_cordon'
        for principal, respaldo_barrido, esperados in (
            (barrido, 'compatible', [barrido, cordon]),
            (barrido, 'contradice', [recoleccion, cordon]),
            (None, 'compatible', [cordon]),
        ):
            with self.subTest(principal=principal, respaldo_barrido=respaldo_barrido):
                publica = {'modo': 'prueba', 'analisis_estado': 'completo', 'foto_valida': True,
                           'problemas': [{'key': k} for k in (barrido, recoleccion, cordon)],
                           'problema_principal': {'key': principal, 'estado': 'seleccionado'},
                           'categorias_contexto': [
                               {'key': barrido, 'respaldo_visual': respaldo_barrido},
                               {'key': recoleccion, 'respaldo_visual': 'compatible'},
                               {'key': cordon, 'respaldo_visual': 'compatible'}]}
                propuesta = P.proponer_solicitudes(publica)
                self.assertEqual(propuesta['servicios'], esperados)
                self.assertEqual(propuesta['criterio'], 'pedidos_explicitos')
                self.assertEqual(propuesta['candidatos'], [barrido, recoleccion, cordon])
                solo_limpieza = dict(publica, categorias_contexto=publica['categorias_contexto'][:2])
                self.assertEqual(P.proponer_solicitudes(solo_limpieza),
                                 P.proponer_solicitudes(dict(solo_limpieza, modo='alto')))

    def test_solicitudes_multiples_sin_cambiar_hallazgos(self):
        r = {'problemas': [{'key': k} for k in ['retiro_escombros', 'retiro_muebles', 'recoleccion']],
             'problema_principal': {'key': 'retiro_muebles', 'estado': 'seleccionado', 'criterio': 'escena'}}
        antes = copy.deepcopy(r)
        p = P.proponer_solicitudes(r)
        self.assertEqual(p['servicios'], ['retiro_escombros', 'retiro_muebles', 'recoleccion'])
        self.assertTrue(p['requiere_confirmacion'])
        self.assertEqual(r, antes)
        r['problema_principal']['criterio'] = 'pedido_explicito'
        self.assertEqual(P.proponer_solicitudes(r)['servicios'], ['retiro_muebles'])

    def test_detalles_accesorios_no_proponen_otro_servicio(self):
        for key in ('volquete_mal_dispuesto', 'situacion_calle'):
            r = {'problemas': [{'key': key}, {'key': 'recoleccion'}],
                 'problema_principal': {'key': key, 'estado': 'seleccionado'}}
            p = P.proponer_solicitudes(r)
            self.assertEqual(p['servicios'], [key])
            self.assertIn('recoleccion', p['candidatos'])

    def test_tapa_especifica_no_borra_vereda_independiente(self):
        r = {'problemas': [{'key': 'tapa_vereda'}, {'key': 'reparacion_vereda'}],
             'problema_principal': {'key': 'reparacion_vereda', 'estado': 'seleccionado'}}
        p = P.proponer_solicitudes(r)
        self.assertEqual(p['servicios'], ['tapa_vereda'])
        self.assertIn('reparacion_vereda', p['candidatos'])
        r['problema_principal']['criterio'] = 'pedido_explicito'
        self.assertEqual(P.proponer_solicitudes(r)['servicios'], ['reparacion_vereda'])

    def test_solicitudes_no_completan_rechazo_o_contexto_faltante(self):
        r = {'problemas': [{'key': 'retiro_muebles'}]}
        for evaluacion, estado in [({'rechazada': True}, 'no_aplica'),
                ({'requiere_foto_complementaria': True}, 'requiere_contexto'),
                ({'ambito': 'indeterminado'}, 'requiere_contexto')]:
            p = P.proponer_solicitudes(dict(r, evaluacion_foto=evaluacion))
            self.assertEqual(p['estado'], estado)
            self.assertEqual(p['servicios'], [])
        r['problemas'].append({'key': 'reparacion_cordon'})
        self.assertEqual(P.proponer_solicitudes(r)['estado'], 'pendiente')

    def test_cero_uno_y_rechazo(self):
        self.assertEqual(P.seleccionar({'problemas': []}, [])['estado'], 'sin_problemas_confirmados')
        r = {'problemas': [{'key': 'retiro_poda'}]}
        self.assertEqual(P.seleccionar(r, [])['criterio'], 'unico_confirmado')
        r['evaluacion_foto'] = {'rechazada': True}
        self.assertEqual(P.seleccionar(r, [])['estado'], 'no_aplica')

    def test_cordon_confirmado_despues_de_un_consenso_de_barrido(self):
        prueba = 'La cara del bloque está desplazada hacia la calle.'
        revision = {'estado': 'confirmado', 'desempate': {
            'decision': 'pieza_desplazada', 'prueba_fisica': prueba}}
        foto = {'problemas': [{'key': 'barrido'}, {'key': 'reparacion_cordon'}],
                'revision_cordon': revision}
        lecturas = [{'ok': True, 'modelo': m, 'prioridad_propuesta': {
            'key': 'barrido', 'criterio': 'escena'}} for m in ('a', 'b')]
        self.assertTrue(P.requiere_comparacion(foto, lecturas))
        candidatos = P.armar_candidatos(foto, lecturas)
        self.assertEqual(candidatos[1]['evidencia_estructural'], [prueba])
        self.assertNotIn('evidencia_estructural', candidatos[0])
        for principal in ('barrido', 'reparacion_cordon', None):
            elegido = P.seleccionar(foto, lecturas, lambda _: {'key': principal})
            self.assertEqual(elegido['key'], principal)
        self.assertEqual(P.seleccionar(foto, lecturas)['key'], 'barrido')
        for estado in ('sin_rotura', 'revision'):
            self.assertFalse(P.requiere_comparacion(dict(foto, revision_cordon={
                **revision, 'estado': estado}), lecturas))
        for lectura in lecturas:
            lectura['prioridad_propuesta']['criterio'] = 'pedido_explicito'
        self.assertFalse(P.requiere_comparacion(foto, lecturas))
        self.assertEqual(P.seleccionar(foto, lecturas)['key'], 'barrido')

    def test_consenso_no_altera_gravedad_secundarios_o_predominante(self):
        r = {'problemas': [{'key': 'retiro_poda', 'gravedad': 2}, {'key': 'recoleccion', 'gravedad': 3}],
             'predominante': 'recoleccion'}
        antes = copy.deepcopy(r)
        v = [{'modelo': m, 'ok': True, 'prioridad_propuesta': {'key': 'retiro_poda', 'criterio': 'escena'}}
             for m in ['a', 'b']]
        self.assertEqual(P.seleccionar(r, v)['key'], 'retiro_poda')
        self.assertEqual(r, antes)
        self.assertEqual(P.seleccionar(dict(r, problemas=list(reversed(r['problemas']))), v)['key'], 'retiro_poda')

    def test_disenso_fallo_duplicados_y_propuesta_descartada_no_seleccionan(self):
        r = {'problemas': [{'key': 'retiro_poda'}, {'key': 'recoleccion'}]}
        v = [{'modelo': m, 'ok': True, 'prioridad_propuesta': {'key': 'retiro_poda', 'criterio': 'escena'}}
             for m in ['a', 'b']]
        for modo in ['unico', 'duplicado', 'fallo', 'ausente', 'otra_key', 'otro_criterio', 'descartada', 'contexto']:
            with self.subTest(modo=modo):
                vv, rr = copy.deepcopy(v), copy.deepcopy(r)
                if modo == 'unico': vv.pop()
                if modo == 'duplicado': vv[1]['modelo'] = 'a'
                if modo == 'fallo': vv[1]['ok'] = False
                if modo == 'ausente': vv[1].pop('prioridad_propuesta')
                if modo == 'otra_key': vv[1]['prioridad_propuesta']['key'] = 'recoleccion'
                if modo == 'otro_criterio': vv[1]['prioridad_propuesta']['criterio'] = 'pedido_explicito'
                if modo == 'descartada':
                    for x in vv: x['prioridad_propuesta']['key'] = 'retiro_escombros'
                if modo == 'contexto': rr['contexto_visual'] = {'suficiente': False}
                self.assertIsNone(P.seleccionar(rr, vv)['key'])

    def test_pedido_explicito_requiere_cita_real_y_compatibilidad(self):
        cats = {'retiro_poda': {}}
        vistas = [{'key': 'retiro_poda'}]
        ctx = [{'key': 'retiro_poda', 'respaldo': 'compatible'}]
        valor = {'key': 'retiro_poda', 'criterio': 'pedido_explicito', 'cita_vecinal': 'retiren las ramas'}
        self.assertEqual(P.normalizar(valor, cats, vistas, 'Por favor retiren las ramas.', ctx),
                         {'key': 'retiro_poda', 'criterio': 'pedido_explicito'})
        for contexto, contexto_cats in [('', ctx), ('Hay basura', ctx), ('retiren las ramas', [])]:
            self.assertIsNone(P.normalizar(valor, cats, vistas, contexto, contexto_cats))
        self.assertIsNone(P.normalizar(valor, cats, [], 'retiren las ramas', ctx))
        self.assertIsNone(P.normalizar({'key': '<script>', 'criterio': 'escena'}, cats, vistas, '', []))

    def _disenso(self):
        r = {'problemas': [{'key': 'retiro_escombros'}, {'key': 'recoleccion'}]}
        v = [
            {'modelo': 'a', 'ok': True, 'prioridad_propuesta': {'key': 'retiro_escombros', 'criterio': 'escena'},
             'categorias': [{'key': 'retiro_escombros', 'evidencia': 'sacos de obra'},
                            {'key': 'recoleccion', 'evidencia': 'bolsas negras'}]},
            {'modelo': 'b', 'ok': True, 'prioridad_propuesta': {'key': 'recoleccion', 'criterio': 'escena'},
             'categorias': [{'key': 'retiro_escombros', 'evidencia': 'Sacos de obra'},
                            {'key': 'recoleccion', 'evidencia': 'tres bolsas'}]},
        ]
        return r, v

    def test_comparacion_solo_ante_disenso_completo(self):
        r, v = self._disenso()
        llamadas = []

        def comparacion(candidatos):
            llamadas.append(candidatos)
            return {'key': 'retiro_escombros', 'fundamento': 'acumulacion_principal', 'evidencia': 'sacos'}

        consenso = copy.deepcopy(v)
        consenso[1]['prioridad_propuesta']['key'] = 'retiro_escombros'
        self.assertEqual(P.seleccionar(r, consenso, comparacion=comparacion)['key'], 'retiro_escombros')
        self.assertEqual(llamadas, [])
        self.assertTrue(P.requiere_comparacion(r, v))
        elegido = P.seleccionar(r, v, comparacion=comparacion)
        self.assertEqual(elegido['key'], 'retiro_escombros')
        self.assertEqual(elegido['criterio'], 'escena')
        self.assertEqual(elegido['motivo'], P.FUNDAMENTOS['acumulacion_principal'])
        self.assertEqual(len(llamadas), 1)
        self.assertEqual([c['key'] for c in llamadas[0]], ['retiro_escombros', 'recoleccion'])
        self.assertEqual(llamadas[0][0]['observaciones'], ['sacos de obra'])

    def test_comparacion_fallida_nula_o_fuera_de_confirmadas_no_inventa(self):
        r, v = self._disenso()
        self.assertEqual(P.seleccionar(r, v)['estado'], 'indeterminado')
        def boom(_candidatos):
            raise TimeoutError('x')
        self.assertEqual(P.seleccionar(r, v, comparacion=boom)['estado'], 'no_evaluado')
        self.assertEqual(
            P.seleccionar(r, v, comparacion=lambda _c: {'key': None, 'fundamento': None, 'evidencia': 'empate'})['estado'],
            'indeterminado')
        self.assertEqual(
            P.seleccionar(r, v, comparacion=lambda _c: {'key': 'volquete_mal_dispuesto', 'fundamento': 'objeto_principal', 'evidencia': 'x'})['estado'],
            'indeterminado')
        self.assertFalse(P.requiere_comparacion(dict(r, contexto_visual={'suficiente': False}), v))
        self.assertFalse(P.requiere_comparacion({'problemas': [{'key': 'retiro_escombros'}]}, v))
        self.assertFalse(P.requiere_comparacion(dict(r, evaluacion_foto={'rechazada': True}), v))

    def test_escena_mixta_sin_prioridad_clara_no_inventa_principal(self):
        r = {'problemas': [
            {'key': 'barrido'}, {'key': 'hidrolavado_grafitis'},
            {'key': 'recoleccion'}, {'key': 'retiro_muebles'},
        ]}
        v = [
            {'modelo': 'a', 'ok': True, 'prioridad_propuesta': {'key': 'recoleccion', 'criterio': 'escena'},
             'categorias': [{'key': 'recoleccion', 'evidencia': 'papeles sueltos'}]},
            {'modelo': 'b', 'ok': True, 'prioridad_propuesta': {'key': 'retiro_muebles', 'criterio': 'escena'},
             'categorias': [{'key': 'retiro_muebles', 'evidencia': 'cajón en la vereda'},
                            {'key': 'barrido', 'evidencia': 'restos en baldosas'}]},
            {'modelo': 'c', 'ok': True, 'prioridad_propuesta': {'key': 'barrido', 'criterio': 'escena'},
             'categorias': [{'key': 'barrido', 'evidencia': 'hojas y papeles'},
                            {'key': 'hidrolavado_grafitis', 'evidencia': 'pintada en la pared'}]},
        ]
        llamadas = []

        def empate(candidatos):
            llamadas.append([c['key'] for c in candidatos])
            return {'key': None, 'fundamento': None, 'evidencia': 'varios focos sin uno principal'}

        self.assertTrue(P.requiere_comparacion(r, v))
        self.assertEqual(P.seleccionar(r, v, comparacion=empate)['estado'], 'indeterminado')
        self.assertEqual(llamadas, [['barrido', 'hidrolavado_grafitis', 'recoleccion', 'retiro_muebles']])
        sin_propuestas = [{'modelo': m, 'ok': True} for m in ['a', 'b', 'c']]
        self.assertFalse(P.requiere_comparacion(r, sin_propuestas))
        self.assertEqual(P.seleccionar(r, sin_propuestas, comparacion=empate)['estado'], 'no_evaluado')
        self.assertEqual(llamadas, [['barrido', 'hidrolavado_grafitis', 'recoleccion', 'retiro_muebles']])

    def test_comparacion_usa_problemas_despues_de_evaluar_ambito(self):
        import evaluacion_foto as E
        r, v = self._disenso()
        for lectura in v:
            lectura['evaluacion_foto'] = {
                'ambito': 'interior', 'evidencia_ambito': 'El colchón está dentro de una habitación.',
                'calidad_suficiente': True, 'contexto_suficiente': True,
            }
        previa = E.aplicar(r, v)
        self.assertTrue(previa['evaluacion_foto']['rechazada'])
        self.assertFalse(P.requiere_comparacion(previa, v))
        self.assertEqual(P.seleccionar(previa, v, comparacion=lambda _c: {'key': 'retiro_escombros'})['estado'],
                         'no_aplica')

    def test_comparacion_guardada_no_vuelve_a_consultar(self):
        r, v = self._disenso()
        veri = {'prioridad_comparacion': {'key': 'retiro_escombros', 'fundamento': 'acumulacion_principal'}}
        self.assertEqual(P.seleccionar(r, v, comparacion=P.desde_guardada(veri))['key'], 'retiro_escombros')
        self.assertEqual(
            P.seleccionar(r, v, comparacion=P.desde_guardada({'prioridad_comparacion_error': True}))['estado'],
            'no_evaluado')
        self.assertIsNone(P.desde_guardada({}))

    def test_comparar_prioridad_usa_el_prompt_dirigido(self):
        from unittest.mock import patch
        import verificador as V
        with patch.object(V, '_imagen_data_url', return_value='data:image/jpeg;base64,QQ=='), \
                patch.object(V, 'MODELO_PRIORIDAD_COMPARACION', 'prueba/prioridad'), \
                patch.object(V, '_llamar', return_value='{"key":"retiro_escombros","fundamento":"acumulacion_principal","evidencia":"sacos"}') as llamada:
            r = V.comparar_prioridad(object(), [{'key': 'retiro_escombros', 'nombre': 'Escombros', 'observaciones': ['sacos']}])
        self.assertEqual(r['key'], 'retiro_escombros')
        modelo, mensajes = llamada.call_args.args[:2]
        self.assertEqual(modelo, 'prueba/prioridad')
        self.assertEqual(llamada.call_args.kwargs['etapa'], 'prioridad_comparacion')
        self.assertEqual(mensajes[0]['content'], V._PROMPT_PRIORIDAD_COMPARACION)
        self.assertNotIn(V.PRIORIDAD[:40], mensajes[0]['content'])


if __name__ == '__main__':
    unittest.main()
