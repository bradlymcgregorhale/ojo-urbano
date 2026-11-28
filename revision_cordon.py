"""Comprueba la geometría del cordón antes de publicar una reparación."""
import copy
import hashlib
import json
from pathlib import Path

import modos_analisis as modos
from prompts import cargar_prompt

KEY = 'reparacion_cordon'
PROMPT = cargar_prompt('dirigidos/cordon_geometria')
REFERENCIAS = Path(__file__).parent / 'eval/vision/private/serving-cordon-103-v1.json'
REFERENCIAS_SHA256 = '9446c6dc9e8b7ffa456e48adf4afb9922ff27374efa5bfae16083491731dcf20'
MODELOS = modos.leer_modelos('VERIFICADORES_CORDON', ausente=None)
ESTADOS = {'rotura_estructural', 'diseno_funcional', 'desgaste_superficial', 'sano', 'indeterminado'}
PIEZAS = {'cordon', 'cuneta_calzada', 'vereda', 'no_identificable'}


MODELO_DESEMPATE = 'openai/gpt-6.2-sol'
DECISIONES_FISICAS = ('pieza_desplazada', 'seccion_perdida', 'sin_obra', 'indeterminado')
ESQUEMA_FISICO = {
    'type': 'object',
    'properties': {'prueba_fisica': {'type': 'string'},
                   'decision': {'type': 'string', 'enum': list(DECISIONES_FISICAS)}},
    'required': ['prueba_fisica', 'decision'], 'additionalProperties': False,
}


def roturas_del_cordon(lecturas):
    return sum(v['estado'] == 'rotura_estructural' and v['pieza'] == 'cordon' for v in lecturas)


def admite_desempate(lecturas):
    # Una abstención sobre el cordón identificado permite consultar el detalle.
    return (len(lecturas) == 3 and roturas_del_cordon(lecturas) == 2
            and all(v['pieza'] == 'cordon' and v['estado'] in {
                'rotura_estructural', 'diseno_funcional', 'desgaste_superficial', 'indeterminado'}
                    for v in lecturas))


def consultar_union(vistas, lecturas):
    import verificador as V
    # Una hipótesis por interpretación, sin identificar los modelos ni contar sus votos.
    hipotesis = [min((v['evidencia'] for v in lecturas
                      if (v['estado'] == 'rotura_estructural') == rotura), key=len)
                 for rotura in (True, False)]
    uniones = ('extremos_de_dos_tramos_desalineados', 'interrupcion_de_la_cara_frontal',
               'dorso_con_vereda', 'frente_continuo', 'no_se_distingue')
    esquema = {'type': 'object', 'properties': {
        'ubicacion_y_superficies': {'type': 'string'},
        'union_visible': {'type': 'string', 'enum': list(uniones)}},
        'required': ['ubicacion_y_superficies', 'union_visible'], 'additionalProperties': False}
    contenido = [{'type': 'text', 'text': json.dumps(sorted(hipotesis), ensure_ascii=False)}, *vistas]
    mensajes = [{'role': 'system', 'content': cargar_prompt('dirigidos/cordon_union')},
                {'role': 'user', 'content': contenido}]
    r = V._extraer_json(V._llamar(MODELO_DESEMPATE, mensajes, max_tokens=700, intentos=1,
                                   etapa='cordon_union', esquema=esquema, esfuerzo='medium'))
    evidencia = r.get('ubicacion_y_superficies')
    if r.get('union_visible') not in uniones or not isinstance(evidencia, str) or not evidencia.strip():
        raise ValueError('Sin lectura de la unión del cordón')
    return {'union_visible': r['union_visible'], 'ubicacion_y_superficies': evidencia.strip()[:500]}


def consultar_frente(img):
    import verificador as V

    def lectura(etapa, campos, vistas):
        esquema = {'type': 'object', 'properties': campos, 'required': list(campos),
                   'additionalProperties': False}
        mensajes = [{'role': 'system', 'content': cargar_prompt('dirigidos/' + etapa)},
                    {'role': 'user', 'content': [
                        {'type': 'image_url', 'image_url': {'url': V._imagen_data_url(im, lado=lado)}}
                        for im, lado in vistas]}]
        return V._extraer_json(V._llamar(MODELO_DESEMPATE, mensajes, max_tokens=750, intentos=1,
                                         etapa=etapa, esquema=esquema, esfuerzo='low'))

    relaciones = ('cano_suelto_delante_del_indicio', 'boca_del_cordon', 'cano_expuesto_por_rotura',
                  'sin_cano_suelto_delante', 'indeterminado')
    posicion = lectura('cordon_objeto_delante', {
        'relacion': {'type': 'string', 'enum': list(relaciones)}, 'rasgo': {'type': 'string'},
        'recuadro': {'type': 'array', 'items': {'type': 'integer'}}}, [(img, 1280)])
    if not isinstance(posicion, dict) or posicion.get('relacion') not in relaciones:
        raise ValueError('Falta la posición del caño respecto del cordón')
    if posicion['relacion'] != 'cano_suelto_delante_del_indicio':
        return None
    caja = posicion.get('recuadro')
    if (not isinstance(caja, list) or len(caja) != 4 or any(type(n) is not int for n in caja)
            or not 0 <= caja[0] < caja[2] <= 1000 or not 0 <= caja[1] < caja[3] <= 1000
            or not isinstance(posicion.get('rasgo'), str) or not posicion['rasgo'].strip()):
        raise ValueError('No se pudo ubicar el frente del cordón junto al caño')
    x, y, derecha, abajo = (n / 1000 for n in caja)
    mx, my = max(.05, .60 * (derecha - x)), max(.05, .60 * (abajo - y))
    ancho, alto = img.size
    recorte = img.crop((max(0, int((x - mx) * ancho)), max(0, int((y - my) * alto)),
                        min(ancho, int((derecha + mx) * ancho)), min(alto, int((abajo + my) * alto))))
    estados = ('tramo_fuera_de_asiento', 'cuerpo_faltante', 'superficie_o_junta', 'no_evaluable')
    frente = lectura('cordon_frente_independiente', {
        'apoyo_y_bordes': {'type': 'string'}, 'evaluacion': {'type': 'string', 'enum': list(estados)}},
        [(img, 900), (recorte, 1400)])
    if (not isinstance(frente, dict) or frente.get('evaluacion') not in estados
            or not isinstance(frente.get('apoyo_y_bordes'), str) or not frente['apoyo_y_bordes'].strip()):
        raise ValueError('Falta la lectura del frente del cordón')
    return {'modelo': MODELO_DESEMPATE, 'recuadro': caja, 'rasgo': posicion['rasgo'].strip()[:500],
            'evaluacion': frente['evaluacion'], 'evidencia': frente['apoyo_y_bordes'].strip()[:500]}


def consultar_desempate(img, lecturas):
    import verificador as V
    ancho, alto = img.size
    banda = img.crop((0, int(alto * .40), ancho, alto))
    vistas = [{'type': 'image_url', 'image_url': {'url': V._imagen_data_url(vista, lado=1400)}}
              for vista in (img, banda)]
    mensajes = [{'role': 'system', 'content': cargar_prompt('dirigidos/cordon_desempate')},
                {'role': 'user', 'content': vistas}]
    respuesta = V._extraer_json(V._llamar(MODELO_DESEMPATE, mensajes, max_tokens=950, intentos=1,
                                           etapa='cordon_desempate', esquema=ESQUEMA_FISICO, esfuerzo='medium'))
    decision = respuesta.get('decision')
    evidencia = respuesta.get('prueba_fisica')
    if decision not in DECISIONES_FISICAS or not isinstance(evidencia, str) or not evidencia.strip():
        raise ValueError('Desempate sin evidencia física del cordón')
    resultado = {'modelo': MODELO_DESEMPATE, 'decision': decision, 'prueba_fisica': evidencia.strip()[:500]}
    if decision == 'pieza_desplazada' and admite_desempate(lecturas):
        resultado['union'] = consultar_union(vistas, lecturas)
    return resultado


def interpretar(valor):
    if (not isinstance(valor, dict) or not isinstance(valor.get('estado'), str)
            or valor['estado'] not in ESTADOS or not isinstance(valor.get('pieza'), str)
            or valor['pieza'] not in PIEZAS or not isinstance(valor.get('evidencia'), str)
            or not valor['evidencia'].strip()):
        raise ValueError('Geometría del cordón sin decisión o evidencia válida')
    return {k: valor[k].strip()[:500] for k in ('estado', 'pieza', 'evidencia')}


def consultar(img, *, omision=False):
    import verificador as V
    modelos = V.modelos_dirigidos(MODELOS)
    if len(set(modelos)) != 3:
        return {'lecturas': [], 'fallo': True}
    try:
        raw = REFERENCIAS.read_bytes()
        if hashlib.sha256(raw).hexdigest() != REFERENCIAS_SHA256:
            raise ValueError('Referencias del cordón modificadas')
        contenido = json.loads(raw)
    except (OSError, ValueError):
        return {'lecturas': [], 'fallo': True}
    contenido.extend([{'type': 'text', 'text': 'Evaluá únicamente esta foto nueva, sin trasladar las etiquetas de los ejemplos:'},
        {'type': 'image_url', 'image_url': {'url': V._imagen_data_url(img, lado=1600)}}])
    ancho, alto = img.size
    for nombre, caja in (
        ('banda inferior', (0, int(alto * .45), ancho, alto)),
        ('banda inferior izquierda', (0, int(alto * .45), max(1, int(ancho * .65)), alto)),
        ('banda inferior derecha', (int(ancho * .35), int(alto * .45), ancho, alto)),
    ):
        contenido.extend([{'type': 'text', 'text': 'Detalle ' + nombre + ' de la MISMA foto nueva:'},
            {'type': 'image_url', 'image_url': {'url': V._imagen_data_url(img.crop(caja), lado=1600)}}])
    def uno(modelo):
        return interpretar(V._extraer_json(V._llamar(modelo,
            [{'role': 'system', 'content': PROMPT}, {'role': 'user', 'content': contenido}],
            max_tokens=1000, etapa='cordon_geometria')))
    resultados = V._map_modelos(modelos, uno)
    lecturas = [dict(modelo=m, **v) for m, v in zip(modelos, resultados) if v is not V._FALLO_MODELO]
    revision = {'lecturas': lecturas, 'fallo': len(lecturas) != 3}
    requiere_prueba = admite_desempate(lecturas) or (omision and roturas_del_cordon(lecturas) == 3)
    if (not revision['fallo'] and requiere_prueba
            and MODELO_DESEMPATE not in modelos and MODELO_DESEMPATE in V.modelos_activos()):
        try:
            revision['desempate'] = consultar_desempate(img, lecturas)
        except Exception:
            modos.fallo('cordon_desempate')
            revision['desempate'] = {'modelo': MODELO_DESEMPATE, 'fallo': True}
    if (not omision and MODELO_DESEMPATE not in modelos and MODELO_DESEMPATE in V.modelos_activos()
            and (revision.get('desempate') or {}).get('decision') != 'seccion_perdida'
            and decidir(revision) == 'confirmado'):
        try:
            frente = consultar_frente(img)
            if frente is not None:
                revision['frente_junto_al_cano'] = frente
        except Exception:
            modos.fallo('cordon_frente_independiente')
            revision['frente_junto_al_cano'] = {'fallo': True}
    return revision


def decidir(revision):
    import verificador as V
    modelos = V.modelos_dirigidos(MODELOS)
    lecturas = revision.get('lecturas') or []
    if (revision.get('fallo') or len(lecturas) != 3
            or {v.get('modelo') for v in lecturas} != set(modelos)):
        return 'revision'
    try:
        lecturas = [interpretar(v) for v in lecturas]
    except ValueError:
        return 'revision'
    roturas = roturas_del_cordon(lecturas)
    desempate = revision.get('desempate') or {}
    frente = revision.get('frente_junto_al_cano') or {}
    if (frente.get('modelo') == MODELO_DESEMPATE and frente.get('evaluacion') == 'superficie_o_junta'
            and not frente.get('fallo') and isinstance(frente.get('evidencia'), str) and frente['evidencia'].strip()
            and desempate.get('decision') != 'seccion_perdida'):
        return 'revision'
    if roturas == 3:
        return 'confirmado'
    # Una abertura detrás de la pieza no corrobora que se haya desplazado hacia la calle.
    if (desempate.get('decision') == 'pieza_desplazada'
            and (desempate.get('union') or {}).get('union_visible') in {'dorso_con_vereda', 'frente_continuo'}):
        return 'revision'
    if (admite_desempate(lecturas) and isinstance(desempate, dict) and not desempate.get('fallo')
            and desempate.get('modelo') == MODELO_DESEMPATE and MODELO_DESEMPATE not in modelos
            and desempate.get('decision') in ('pieza_desplazada', 'seccion_perdida')
            and isinstance(desempate.get('prueba_fisica'), str) and desempate['prueba_fisica'].strip()):
        return 'confirmado'
    if all(v['estado'] in {'diseno_funcional', 'desgaste_superficial', 'sano'}
           and v['pieza'] == 'cordon' for v in lecturas):
        return 'sin_rotura'
    return 'revision'


def aplicar(salida, revision, *, posible=None):
    r = copy.deepcopy(salida)
    estado = decidir(revision)
    veri = r.setdefault('detalle', {}).setdefault('verificacion', {})
    prueba = revision.get('desempate') or {}
    if posible and estado == 'confirmado' and not (
            prueba.get('modelo') == MODELO_DESEMPATE and not prueba.get('fallo')
            and all(v.get('modelo') != MODELO_DESEMPATE for v in revision['lecturas'])
            and prueba.get('decision') == 'seccion_perdida'
            and isinstance(prueba.get('prueba_fisica'), str) and prueba['prueba_fisica'].strip()):
        estado = 'revision'
    veri['revision_cordon'] = dict(copy.deepcopy(revision), estado=estado)
    if posible:
        veri['revision_cordon']['revisada_desde_posibles'] = True
    if posible and estado == 'confirmado':
        fuentes = [v['modelo'] for v in revision['lecturas']
                   if v['estado'] == 'rotura_estructural' and v['pieza'] == 'cordon']
        r['problemas'].append({'key': KEY, 'nombre': posible['nombre'], 'origen': 'foto',
                               'fuentes': [*fuentes, MODELO_DESEMPATE], 'gravedad': None})
        r['posibles'] = [p for p in r['posibles'] if p['key'] != KEY]
        r['en_duda'] = [k for k in r.get('en_duda') or [] if k != KEY]
        r['descripcion'] = 'Hallazgos confirmados: ' + ', '.join(p.get('nombre') or p['key']
                                                                 for p in r['problemas']) + '.'
    if estado == 'confirmado':
        return r
    anteriores = [c for c in r.get('problemas') or [] if c.get('key') == KEY]
    if not anteriores:
        return r
    motivo = ('El cordón conserva su estructura; no se confirmó una rotura que requiera reparación.'
              if estado == 'sin_rotura' else
              'Las lecturas del cordón no coinciden en una rotura estructural. Requiere revisión.')
    veri['revision_cordon']['confirmadas_previas'] = copy.deepcopy(anteriores)
    r['problemas'] = [c for c in r['problemas'] if c.get('key') != KEY]
    r['posibles'] = [c for c in r.get('posibles') or [] if c.get('key') != KEY]
    r['en_duda'] = [k for k in r.get('en_duda') or [] if k != KEY]
    entrada = dict(anteriores[0], gravedad=None, arbitro='rechazar' if estado == 'sin_rotura' else None,
                   motivo=motivo, revision_geometria=estado)
    r['posibles'].append(entrada)
    if estado == 'revision':
        r['en_duda'].append(KEY)
    r['hay_problema'] = bool(r['problemas'])
    r['hay_reclamo'] = bool(r['problemas'] or r.get('categorias_contexto'))
    r['gravedad_maxima'] = max((c.get('gravedad') or 0 for c in r['problemas']), default=0) or None
    otros = '; '.join(c.get('nombre') or c['key'] for c in r['problemas'])
    r['descripcion'] = motivo + (' Otros hallazgos: ' + otros + '.' if otros else '')
    return r


def revisar(img, salida):
    import modos_analisis as modos
    perfil = modos.perfil_actual()
    veri = (salida.get('detalle') or {}).get('verificacion') or {}
    if (veri.get('activa') is not True or not perfil or perfil.modo != 'alto'
            or salida.get('foto_valida') is False):
        return salida
    problemas = salida.get('problemas') or []
    cordones = [p for p in problemas if p.get('key') == KEY]
    posible = None
    if not any(p.get('origen') != 'contexto_vecinal' for p in cordones):
        if cordones or not any(p.get('key') == 'retiro_escombros'
                               and p.get('origen') != 'contexto_vecinal'
                               and set(p.get('fuentes') or []) - {'modelo_local'} for p in problemas):
            return salida
        posible = next((p for p in salida.get('posibles') or []
                        if p.get('key') == KEY and p.get('origen') == 'foto'), None)
        if not posible:
            return salida
    revision = consultar(img, omision=True) if posible else consultar(img)
    if revision.get('fallo'):
        modos.fallo('cordon_geometria')
    if posible:
        return aplicar(salida, revision, posible=posible)
    return aplicar(salida, revision)
