"""Elegibilidad final del retiro, separada del reconocimiento de material."""
import copy
import re

import revision_escombros_publica as revision_publica

KEY = "retiro_escombros"
CODIGO = "1462821340520"
CODIGO_OBRA_SERVICIOS = "154014"
DESCRIPCION_CONTEXTUAL = ("El vecino informa escombros en las bolsas de la vía pública; "
                         "el contenido no se confirma sólo por la imagen.")


def es_obra_servicios(entrada):
    return str(entrada.get("codigo", "")) == CODIGO_OBRA_SERVICIOS


def requiere_obra_servicios(salida):
    return bool((salida.get("detalle", {}).get("verificacion") or {}).get("activa")) and any(
        es_obra_servicios(c) for campo in ("problemas", "categorias_contexto", "posibles")
        for c in salida.get(campo) or [])


def aplicar_obra_servicios(salida, revision):
    """No equiparar una denuncia de obras de servicios con retiro de escombros."""
    r = copy.deepcopy(salida)
    r["detalle"]["verificacion"]["contexto_obra_servicios"] = revision
    if not revision.get("aceptado"):
        rechazado = revision.get("estado") == "rechazado" and not revision.get("fallo")
        motivo = ("No se pudo validar el reclamo de obras de servicios públicos."
                  if not rechazado else
                  "El comentario no describe restos de una obra de servicios públicos que impidan el paso por la vereda.")
        quitados = []
        for campo in ("problemas", "categorias_contexto", "posibles"):
            quitados += [c for c in r[campo] if es_obra_servicios(c)]
            r[campo] = [c for c in r[campo] if not es_obra_servicios(c)]
        if quitados:
            entrada = dict(quitados[0])
            # categorias_contexto usa un conteo, no la lista de fuentes que
            # esperan problemas/posibles y su serializador público.
            if not isinstance(entrada.get("fuentes"), list):
                entrada["fuentes"] = ["contexto_vecinal"]
            r["descartados_por_foto"].append(dict(entrada, motivo_descarte=motivo))
            r["posibles"].append(dict(entrada, gravedad=None, origen="contexto_vecinal",
                arbitro="rechazar" if rechazado else None, motivo=motivo))
            # Reconstruir con lo que sigue vigente. La descripción previa
            # puede afirmar la categoría recién retirada como otro hallazgo.
            partes = []
            contextual = any(es_escombros(c) and c.get("origen") == "contexto_vecinal"
                             for c in r["problemas"])
            if contextual:
                partes.append(DESCRIPCION_CONTEXTUAL)
            alcance = r.get("verificacion_escombros") or {}
            if alcance.get("estado") in {"excluido", "indeterminado"}:
                partes.append(alcance["motivo"])
            otros = [c["nombre"] for c in r["problemas"]
                     if not (contextual and es_escombros(c))]
            if otros:
                partes.append("Otros hallazgos: " + "; ".join(otros) + ".")
            if r["categorias_contexto"]:
                partes.append("Otros reclamos del texto: " + "; ".join(
                    c.get("nombre") or c.get("codigo") or c.get("key", "")
                    for c in r["categorias_contexto"]) + ".")
            r["descripcion"] = " ".join(partes + [motivo])
    r["hay_problema"] = bool(r["problemas"])
    r["hay_reclamo"] = bool(r["problemas"] or r["categorias_contexto"])
    r["gravedad_maxima"] = max((c.get("gravedad") or 0 for c in r["problemas"]), default=0) or None
    return r


def es_escombros(entrada):
    return (entrada.get("key") in {KEY, "recoleccion_restos_obra"}
            or str(entrada.get("codigo", "")) == CODIGO)


def requiere_revision(salida, contexto):
    veri = (salida.get("detalle") or {}).get("verificacion") or {}
    if not veri.get("activa"):
        return False
    if any(es_escombros(c) for campo in
           ("problemas", "posibles", "categorias_contexto", "descartados_por_foto")
           for c in salida.get(campo) or []):
        return True
    local = (salida.get("detalle") or {}).get("modelo_local") or {}
    return (any(p.get("key") == KEY and p.get("score", 0) >= .70
                for p in local.get("probabilidades") or [])
            or bool(re.search(r"escombr|cascot|restos?\s+de\s+obra", contexto or "", re.I)))


def _recoleccion_previa(salida):
    """Recupera el consenso que una reclasificación local desplazó."""
    problemas = salida.get('problemas') or []
    candidatos = [c for c in problemas if c.get('key') == 'recoleccion']
    if (not candidatos and any(es_escombros(c) and c.get('reclasificado_por') == 'modelo_local'
                               for c in problemas)
            and any(c.get('key') == 'recoleccion' for c in salida.get('posibles') or [])):
        veri = (salida.get('detalle') or {}).get('verificacion') or {}
        candidatos = [c for c in veri.get('confirmadas') or [] if c.get('key') == 'recoleccion']
    return next((c for c in candidatos if len(
        set(c.get('fuentes') or []) - {'modelo_local', 'contexto_vecinal', 'revision_alcance'}) >= 2), None)


def _basura_publica_visible(salida, revision):
    """Una negativa sobre escombros no borra cartones públicos corroborados."""
    if (revision.get('fallo') or revision.get('afirmacion_explicita')
            or revision.get('estado') == 'excluido'
            or revision.get('material_contradictorio') is not True):
        return False
    revisiones = revision.get('revisiones') or []
    if len({r.get('modelo') for r in revisiones if r.get('modelo')}) < 2:
        return False
    negativos = set()
    for r in revisiones:
        if (r.get('ubicacion') != 'publica'
                or r.get('afirmacion_vecinal') != 'no_menciona'
                or r.get('presentacion') not in {'bolsas_chicas_o_suelto', 'sin_pila'}
                or r.get('material') not in {
                    'incompatible_visible', 'indeterminado', 'oculto_o_ambiguo'}):
            return False
        # Un material indeterminado solo es neutro si el revisor descarta
        # una pila candidata. No extrapolar el cartón a otras bolsas cerradas.
        if r.get('material') == 'indeterminado' and r.get('presentacion') != 'sin_pila':
            return False
        if r.get('material') == 'incompatible_visible' and r.get('hay_bolsas_opacas_o_parciales') != 'no':
            return False
        if r.get('material') == 'incompatible_visible' and r.get('modelo'):
            negativos.add(r['modelo'])
    # Un lector que no ve dentro de una bolsa no contradice dos lecturas
    # explícitas de residuos comunes. Un voto de escombros sí lo haría.
    hay_ocultos = any(r.get('material') == 'oculto_o_ambiguo' for r in revisiones)
    return (bool(negativos) and (not hay_ocultos or len(negativos) >= 2)
            and _recoleccion_previa(salida) is not None)


def _material_publico_disputado(salida, revision):
    """Conserva la duda entre servicios sin confirmar ninguno de ellos."""
    if (salida.get('foto_valida') is False or revision.get('fallo')
            or revision.get('afirmacion_explicita') or revision.get('contexto_resuelve')
            or revision.get('basura_independiente') is True
            or revision.get('estado') != 'apto'
            or revision.get('material_contradictorio') is not True
            or revision.get('material_visible_confirmado') is not True
            or _recoleccion_previa(salida) is None):
        return False
    revisiones = revision.get('revisiones') or []
    for r in revisiones:
        if (r.get('ubicacion') != 'publica'
                or r.get('presentacion') != 'bolsas_chicas_o_suelto'
                or r.get('hay_bolsas_opacas_o_parciales') != 'no'
                or r.get('afirmacion_vecinal') != 'no_menciona'
                or r.get('material') not in {'escombros_visible', 'incompatible_visible'}):
            return False
    positivos = {r.get('modelo') for r in revisiones
                 if r.get('modelo') and r.get('material') == 'escombros_visible'}
    negativos = {r.get('modelo') for r in revisiones
                 if r.get('modelo') and r.get('material') == 'incompatible_visible'}
    return len(positivos) >= 2 and bool(negativos) and positivos.isdisjoint(negativos)


def _escombros_visibles_sin_corroborar(salida, revision):
    """Un lector ve material y los demás no pueden distinguir las bolsas."""
    verificacion = (salida.get('detalle') or {}).get('verificacion') or {}
    dirigida = verificacion.get('segunda_mirada') or {}
    if (salida.get('foto_valida') is False or revision.get('fallo')
            or dirigida.get('negaron') or dirigida.get('fallo')
            or KEY in (verificacion.get('adjudicadas_dirigidas') or [])
            or revision.get('estado') != 'apto'
            or revision.get('material_contradictorio')
            or revision.get('afirmacion_explicita') or revision.get('contexto_resuelve')
            or any(es_escombros(c) for c in salida.get('problemas') or [])
            or any(es_escombros(c) for c in salida.get('descartados_por_foto') or [])
            or any(es_escombros(c) and c.get('arbitro') == 'rechazar'
                   and set(c.get('fuentes') or []) != {'modelo_local'}
                   for c in salida.get('posibles') or [])):
        return None
    local = (salida.get('detalle') or {}).get('modelo_local') or {}
    if not any(p.get('key') == KEY and p.get('score', 0) >= .95
               for p in local.get('probabilidades') or []):
        return None
    revisiones = revision.get('revisiones') or []
    modelos = {v.get('modelo') for v in revisiones if v.get('modelo')}
    if len(modelos) < 2 or len(modelos) != len(revisiones):
        return None
    for v in revisiones:
        if (v.get('ubicacion') != 'publica'
                or v.get('presentacion') != 'bolsas_chicas_o_suelto'
                or v.get('afirmacion_vecinal') != 'no_menciona'
                or v.get('hay_bolsas_opacas_o_parciales') != 'si'
                or v.get('material') not in {'escombros_visible', 'oculto_o_ambiguo'}):
            return None
    positivos = [v for v in revisiones if v['material'] == 'escombros_visible']
    if len(positivos) != 1 or not str(positivos[0].get('evidencia_material') or '').strip():
        return None
    return positivos[0]['modelo']


def _lectores_de_bolsas_opacas(revision):
    """Lectores que revisaron el material y sólo identificaron bolsas opacas."""
    if (revision.get('estado') != 'apto'
            or revision.get('afirmacion_explicita') or revision.get('contexto_resuelve')):
        return set()
    lecturas = revision.get('revisiones') or []
    modelos = {v.get('modelo') for v in lecturas if v.get('modelo')}
    if len(modelos) < 2 or len(modelos) != len(lecturas) or not all(
            v.get('ubicacion') == 'publica'
            and v.get('material') == 'oculto_o_ambiguo'
            and v.get('hay_bolsas_opacas_o_parciales') == 'si'
            and v.get('afirmacion_vecinal') == 'no_menciona' for v in lecturas):
        return set()
    return modelos


def _sin_recoleccion_independiente(salida, revision):
    if (salida.get('foto_valida') is False or revision.get('fallo')
            or revision.get('estado') != 'apto' or revision.get('basura_independiente')):
        return False
    lecturas = revision.get('revisiones') or []
    modelos = {v.get('modelo') for v in lecturas if v.get('modelo')}
    if len(modelos) < 2 or len(modelos) != len(lecturas) or not all(
            v.get('ubicacion') == 'publica'
            and v.get('presentacion') == 'bolsas_chicas_o_suelto'
            and v.get('residuos_comunes_independientes') == 'no' for v in lecturas):
        return False
    veri = salida['detalle']['verificacion']
    contexto = (salida['categorias_contexto'] + (veri.get('por_contexto') or [])
                + [c for c in salida['problemas'] + salida['posibles']
                   if c.get('origen') == 'contexto_vecinal'
                   or 'contexto_vecinal' in (c.get('fuentes') or [])])
    return not any(c.get('key') == 'recoleccion' for c in contexto)


def _recuento_bolsas(revision):
    lecturas = {v['modelo']: revision_publica.campos_recuento(v)
                for v in revision.get('revisiones') or []
                if v.get('modelo') and v.get('ubicacion') == 'publica'}
    conteos = sorted((v['bolsas_visibles'] for v in lecturas.values() if v), reverse=True)
    if len(conteos) < 2:
        return None, None
    minimo = conteos[1]
    exactas = sum(v.get('bolsas_visibles') == minimo
                  and v.get('bolsas_adicionales_posibles') is False for v in lecturas.values())
    compatible = all((v.get('bolsas_visibles') == minimo
                      and v.get('bolsas_adicionales_posibles') is not True)
                     or (v.get('bolsas_visibles', minimo) < minimo
                         and v.get('bolsas_adicionales_posibles') is True)
                     for v in lecturas.values())
    exacto = exactas >= 2 and compatible and not revision.get('fallo')
    return minimo, minimo if exacto else None


def _respaldo_visual(salida, key):
    lectores = ((salida.get('detalle') or {}).get('verificacion') or {}).get('verificadores') or []
    return {v['modelo'] for v in lectores if v.get('ok') is True and v.get('modelo')
            and any(c.get('key') == key and not c.get('anulada_por')
                    and str(c.get('evidencia') or '').strip()
                    for c in v.get('categorias') or [])}


def _retiros_visibles_publicos(salida, revision):
    """Preserva consensos propios cuando la duda se limita a escombros (#45)."""
    if (salida.get('foto_valida') is False or revision.get('fallo')
            or revision.get('afirmacion_explicita') or revision.get('contexto_resuelve')):
        return set()
    lecturas = revision.get('revisiones') or []
    modelos = {v.get('modelo') for v in lecturas if v.get('modelo')}
    if len(modelos) < 2 or len(modelos) != len(lecturas):
        return set()
    for v in lecturas:
        if (v.get('ubicacion') != 'publica'
                or v.get('presentacion') not in {'bolsas_chicas_o_suelto', 'sin_pila'}
                or v.get('afirmacion_vecinal') != 'no_menciona'
                or v.get('hay_bolsas_opacas_o_parciales') == 'si'):
            return set()
        if (v.get('hay_bolsas_opacas_o_parciales') != 'no'
                and v.get('presentacion') != 'sin_pila'):
            return set()
    verificadores = ((salida.get('detalle') or {}).get('verificacion') or {}).get('verificadores') or []
    conservados = set()
    for c in salida.get('problemas') or []:
        key = c.get('key')
        if key not in {'retiro_poda', 'retiro_muebles'}:
            continue
        fuentes = set(c.get('fuentes') or []) - {'modelo_local', 'contexto_vecinal', 'revision_alcance'}
        respaldo = {v.get('modelo') for v in verificadores if v.get('ok') is True
                    and v.get('modelo') in fuentes and any(
                        voto.get('key') == key and not voto.get('anulada_por')
                        and str(voto.get('evidencia') or '').strip()
                        for voto in v.get('categorias') or [])}
        if len(respaldo) >= 2:
            conservados.add(key)
    return conservados


def _persona_sin_escombros_visibles(salida, revision):
    """Dos negativas de material, sin ocultos ni un testigo de escombros."""
    if (revision.get('fallo') or revision.get('afirmacion_explicita')
            or not any(c.get('key') == 'situacion_calle' for c in salida.get('problemas') or [])
            or any(es_escombros(c) for c in salida.get('categorias_contexto') or [])
            or salida.get('foto_valida') is False):
        return False
    negativos = set()
    for v in revision.get('revisiones') or []:
        if (not v.get('modelo') or v.get('ubicacion') != 'publica'
                or v.get('afirmacion_vecinal') != 'no_menciona'
                or not isinstance(v.get('evidencia_material'), str)
                or not v['evidencia_material'].strip()):
            return False
        if (v.get('material') == 'incompatible_visible'
                and v.get('hay_bolsas_opacas_o_parciales') == 'no'
                and v.get('presentacion') in {'bolsas_chicas_o_suelto', 'sin_pila'}):
            negativos.add(v['modelo'])
        elif not (v.get('presentacion') == 'sin_pila'
                  and v.get('material') == 'indeterminado'
                  and v.get('hay_bolsas_opacas_o_parciales') in {'no', 'indeterminado'}):
            return False
    return len(negativos) >= 2


def aplicar(salida, revision, categorias, leer_carga=None):
    """Aplica el veto después de fusión y ruteo textual, sin crear votos visuales."""
    r = copy.deepcopy(salida)
    diagnostico = revision_publica.Decision(salida)
    claves_escombros = {KEY} | {c.get("key") for campo in revision_publica.COLECCIONES[:-1]
                                for c in salida.get(campo) or [] if es_escombros(c) and c.get("key")}
    veri = r["detalle"]["verificacion"]
    veri["alcance_escombros"] = revision
    if _persona_sin_escombros_visibles(salida, revision):
        # La ubicación pública no convierte mantas en una pila de obra.
        diagnostico.anotar('escombros_excluidos_por_material', claves_escombros)
        r['problemas'] = [c for c in r['problemas'] if not es_escombros(c)]
        r['posibles'] = [c for c in r['posibles'] if not es_escombros(c)]
        r['en_duda'] = [k for k in r['en_duda'] if k not in claves_escombros]
        for k in claves_escombros:
            veri.setdefault('fuentes_en_duda', {}).pop(k, None)
        veri['escombros_excluidos_por_material'] = True
        r['verificacion_escombros'] = {
            'estado': 'excluido', 'basado_en_contexto': False, 'requiere_nueva_foto': False,
            'motivo': 'Las revisiones identifican materiales incompatibles con escombros, '
                      'sin contenido oculto ni restos de obra corroborados.'}
        r['hay_problema'] = bool(r['problemas'])
        r['hay_reclamo'] = bool(r['problemas'] or r['categorias_contexto'])
        r['gravedad_maxima'] = max((c.get('gravedad') or 0 for c in r['problemas']), default=0) or None
        veri['decision_alcance'] = diagnostico.terminar(r)
        return r
    apto = revision.get("estado") == "apto"
    contradiccion = revision.get("material_contradictorio") is True
    contextual = apto and not contradiccion and revision.get("contexto_resuelve") is True
    afirmado = revision.get("afirmacion_explicita") is True
    existentes = [c for c in r["problemas"] if es_escombros(c)]
    solo_texto = bool(existentes) and all(
        set(c.get("fuentes") or []) <= {"contexto_vecinal"} for c in existentes)
    uso_contexto = contextual and (not existentes or solo_texto or
                                    revision.get("material_visible_confirmado") is not True)
    retirar = not apto or contradiccion or (solo_texto and not contextual)
    candidato = bool(existentes or afirmado or any(
        es_escombros(c) for campo in ("posibles", "categorias_contexto", "descartados_por_foto")
        for c in salida.get(campo) or []))
    motivo = revision.get("motivo") or "No se pudo validar el alcance del retiro."
    if solo_texto and apto and not contextual:
        motivo = "La foto no confirma escombros y el comentario no resuelve el contenido de estas bolsas."
    if contradiccion and apto:
        motivo = "El contenido visible contradice el retiro de escombros. Hace falta aclarar qué contienen las bolsas."
    revisar_material = retirar and candidato and _material_publico_disputado(salida, revision)
    lector_pendiente = _escombros_visibles_sin_corroborar(salida, revision)
    if revisar_material:
        motivo = ("Se observan residuos en la vía pública, pero hay evidencia contradictoria "
                  "sobre si son residuos comunes o restos de obra. "
                  "Requiere revisión del tipo de residuos antes de elegir el servicio.")
    retirados = []
    conservar_basura = _basura_publica_visible(salida, revision)
    if retirar and conservar_basura:
        diagnostico.anotar('conservar_basura_publica', ['recoleccion'])
    if retirar and conservar_basura and not any(c.get('key') == 'recoleccion' for c in r['problemas']):
        r['problemas'].append(copy.deepcopy(_recoleccion_previa(salida)))
        r['posibles'] = [c for c in r['posibles'] if c.get('key') != 'recoleccion']
    if retirar:
        regla = ("alcance_excluido" if revision.get("estado") == "excluido" else
                 "alcance_indeterminado" if not apto else
                 "material_contradictorio" if contradiccion else "contexto_sin_respaldo")
        diagnostico.anotar(regla, claves_escombros)
        retirados = existentes
        r["problemas"] = [c for c in r["problemas"] if not es_escombros(c)]
        r["categorias_contexto"] = [c for c in r["categorias_contexto"] if not es_escombros(c)]
        r["posibles"] = [c for c in r["posibles"] if not es_escombros(c)]
        if candidato:
            r["posibles"].append({
                "key": KEY, "nombre": categorias[KEY]["nombre"], "gravedad": None,
                "fuentes": ["revision_alcance"], "origen": "foto",
                "arbitro": "rechazar" if revision.get("estado") == "excluido" else None,
                "motivo": motivo})
    elif contextual:
        diagnostico.anotar("escombros_por_contexto", claves_escombros)
        if uso_contexto:
            # El contenido lo informó una persona. Los revisores de alcance
            # no se cuentan como testigos visuales del material oculto.
            r["problemas"] = [c for c in r["problemas"] if not es_escombros(c)]
            r["problemas"].append({
                "key": KEY, "nombre": categorias[KEY]["nombre"],
                "gravedad": max((c.get("gravedad") or 2 for c in existentes), default=2),
                "fuentes": ["contexto_vecinal"], "origen": "contexto_vecinal",
                "respaldo_visual": "compatible"})
        r["posibles"] = [c for c in r["posibles"] if not es_escombros(c)]
        r["categorias_contexto"] = [c for c in r["categorias_contexto"] if not es_escombros(c)]
        r["descartados_por_foto"] = [c for c in r["descartados_por_foto"] if not es_escombros(c)]
        reclamos_originales = list(salida.get("categorias_contexto") or []) + list(
            veri.get("por_contexto") or [])
        if not r["categorias_contexto"] and (
                salida.get("foto_valida") is not False or
                (reclamos_originales and all(es_escombros(c) for c in reclamos_originales))):
            r["foto_valida"], r["foto_valida_estado"] = True, "corresponde"

    # No mandar un camión de basura por las mismas bolsas excluidas o por
    # las que el vecino identificó como escombros. Conservar otra basura
    # pública únicamente cuando la revisión identifica residuos aparte.
    if contextual or (retirar and candidato) or revision.get("estado") == "excluido":
        quitar = {"recoleccion"} if (revision.get("basura_independiente") is not True
                                     and not conservar_basura) else set()
        conservar_retiros = _retiros_visibles_publicos(salida, revision)
        if conservar_retiros:
            diagnostico.anotar('conservar_retiros_visibles_publicos', conservar_retiros)
        quitar.update({"retiro_muebles", "retiro_poda"} - set(
            revision.get("otros_retiros_independientes") or []) - conservar_retiros)
        if quitar:
            diagnostico.anotar("retirar_servicios_sin_residuos_independientes", quitar)
        retirados += [c for c in r["problemas"] if c.get("key") in quitar]
        for campo in ("problemas", "categorias_contexto", "posibles"):
            r[campo] = [c for c in r[campo] if c.get("key") not in quitar]
    if revisar_material:
        diagnostico.anotar("material_publico_disputado", [KEY, "recoleccion"])
        coleccion = copy.deepcopy(_recoleccion_previa(salida))
        r['posibles'] = [c for c in r['posibles'] if c.get('key') != 'recoleccion']
        r['posibles'].append(dict(coleccion, gravedad=None, origen='foto',
                                 arbitro=None, motivo=motivo))
        retirados = [c for c in retirados if c.get('key') != 'recoleccion']
        if 'recoleccion' not in r['en_duda']:
            r['en_duda'].append('recoleccion')
        veri.setdefault('fuentes_en_duda', {})['recoleccion'] = list(coleccion['fuentes'])
    if retirar or contextual:
        r["en_duda"] = [k for k in r["en_duda"] if k != KEY]
        if retirar and revision.get("estado") != "excluido" and any(
                es_escombros(c) for c in r["posibles"]):
            r["en_duda"].append(KEY)
            veri.setdefault("fuentes_en_duda", {})[KEY] = ["revision_alcance"]
        for c in retirados:
            r["descartados_por_foto"].append(dict(c, motivo_descarte=motivo))
        # No conservar una descripción consolidada que niegue el material
        # contextual o afirme un retiro que acaba de quedar excluido.
        otros = [c["nombre"] for c in r["problemas"] if not es_escombros(c)]
        nota = ("Se observan residuos comunes en la vía pública; no se confirmaron escombros."
                if conservar_basura else
                DESCRIPCION_CONTEXTUAL if uso_contexto else
                "Se observan escombros en bolsas chicas o sueltos en la vía pública."
                if contextual else motivo)
        if contextual or retirados or any(es_escombros(c) for c in r["posibles"]):
            r["descripcion"] = nota + (" Otros hallazgos: " + "; ".join(otros) + "." if otros else "")
    if lector_pendiente:
        motivo = ("Hay indicios de restos de obra en bolsas parcialmente cerradas. "
                  "Falta corroborar el material para elegir el servicio de retiro.")
        diagnostico.anotar('escombros_visibles_sin_corroborar', claves_escombros)
        r['posibles'] = [c for c in r['posibles'] if not es_escombros(c)]
        r['posibles'].append({'key': KEY, 'nombre': categorias[KEY]['nombre'],
            'gravedad': None, 'fuentes': [lector_pendiente], 'origen': 'foto',
            'arbitro': None, 'motivo': motivo})
        if KEY not in r['en_duda']:
            r['en_duda'].append(KEY)
        veri.setdefault('fuentes_en_duda', {})[KEY] = [lector_pendiente]
        if revision.get('basura_independiente') is not True:
            reco = [c for c in r['problemas'] if c.get('key') == 'recoleccion']
            if reco:
                diagnostico.anotar('recoleccion_pendiente_por_material', ['recoleccion'])
                r['problemas'] = [c for c in r['problemas'] if c.get('key') != 'recoleccion']
                r['posibles'] = [c for c in r['posibles'] if c.get('key') != 'recoleccion']
                r['posibles'].append(dict(reco[0], gravedad=None, origen='foto',
                                         arbitro=None, motivo=motivo))
                if 'recoleccion' not in r['en_duda']:
                    r['en_duda'].append('recoleccion')
                veri.setdefault('fuentes_en_duda', {})['recoleccion'] = list(reco[0]['fuentes'])
        otros = [c['nombre'] for c in r['problemas']]
        r['descripcion'] = motivo + (" Otros hallazgos: " + "; ".join(otros) + "." if otros else "")
    lectores_opacos = _lectores_de_bolsas_opacas(revision)
    consenso_opaco = bool(lectores_opacos and not revision.get('fallo'))

    def sin_respaldo_material(c):
        if not es_escombros(c):
            return False
        if c.get('reclasificado_por') == 'modelo_local':
            return True
        if not lectores_opacos:
            return False
        previos = _respaldo_visual(salida, c.get('key'))
        if consenso_opaco and len(previos) < 2:
            return True
        # Una lectura ausente no confirma el material. Sólo cuentan como
        # respaldo las fuentes que no retiraron su identificación al revisarla.
        participantes = (revision.get('registro_publico') or {}).get('participantes') or []
        faltantes = {v['modelo'] for v in participantes if v.get('modelo') and v.get('estado') == 'sin_respuesta_valida'}
        sin_confirmacion = ((len(lectores_opacos) >= 3 and previos <= lectores_opacos) or
                            (revision.get('fallo') and bool(faltantes - lectores_opacos)
                             and bool(previos & lectores_opacos) and len(previos - lectores_opacos) < 2))
        return (sin_confirmacion
                and not c.get('segunda_mirada') and not (veri.get('segunda_mirada') or {}).get('confirmaron'))

    material_oculto = (candidato and not contextual
        and revision.get('material_visible_confirmado') is not True
        and any(sin_respaldo_material(c) for c in r['problemas']))
    if material_oculto:
        motivo = ('No se pudo identificar el contenido de las bolsas. Indicá qué contienen '
                  'para evaluar el servicio; la ubicación pública no confirma el material.')
        # No tomar como cuatro testigos de escombros a lectores que solo vieron bolsas.
        candidatos_ocultos = [c for c in r['problemas']
                               if sin_respaldo_material(c)]
        for c in candidatos_ocultos:
            key = c['key']
            diagnostico.anotar('material_oculto_sin_respaldo', [key])
            r['problemas'] = [x for x in r['problemas'] if x.get('key') != key]
            r['posibles'] = [x for x in r['posibles'] if x.get('key') != key]
            fuentes = sorted({v['modelo'] for v in veri.get('verificadores') or []
                if v.get('ok') is True and v.get('modelo') and any(
                    x.get('key') == key and not x.get('anulada_por')
                    for x in v.get('categorias') or [])})
            pendiente = {k: copy.deepcopy(v) for k, v in c.items()
                         if k not in {'confianza', 'reclasificado_por', 'parte', 'patente'}}
            pendiente.update(gravedad=None, fuentes=fuentes or ['revision_alcance'],
                             origen='foto', arbitro=None, motivo=motivo)
            r['posibles'].append(pendiente)
            if key not in r['en_duda']: r['en_duda'].append(key)
            veri.setdefault('fuentes_en_duda', {})[key] = pendiente['fuentes']
        previa = _recoleccion_previa(salida)
        if (candidatos_ocultos and previa and salida.get('foto_valida') is not False
                and revision.get('estado') == 'apto'
                and not revision.get('afirmacion_explicita')
                and not revision.get('material_contradictorio')
                and not (consenso_opaco and _sin_recoleccion_independiente(salida, revision))
                and len(_respaldo_visual(salida, 'recoleccion')) >= 2
                and not any(c.get('key') == 'recoleccion' for c in r['problemas'])):
            r['problemas'].append(copy.deepcopy(previa))
            r['posibles'] = [c for c in r['posibles'] if c.get('key') != 'recoleccion']
            r['en_duda'] = [k for k in r['en_duda'] if k != 'recoleccion']
            diagnostico.anotar('conservar_basura_publica', ['recoleccion'])
        otros = [c['nombre'] for c in r['problemas']]
        r['descripcion'] = motivo + (" Otros hallazgos: " + "; ".join(otros) + "." if otros else "")
    revisar_recoleccion_opaca = False
    if (consenso_opaco and not any(es_escombros(c) for c in r['problemas'])
            and _sin_recoleccion_independiente(salida, revision)):
        reco = next((c for c in r['problemas'] if c.get('key') == 'recoleccion'), None)
        # leer_carga devuelve (modelo, evidencia) si las bolsas se comportan como carga de obra.
        carga = leer_carga() if reco and leer_carga and salida.get('foto_valida') is not False else None
        if carga:
            r['problemas'].remove(reco)
            r['problemas'].append({'key': KEY, 'nombre': categorias[KEY]['nombre'],
                                   'gravedad': reco.get('gravedad') or 2, 'fuentes': [carga[0]],
                                   'origen': 'foto', 'evidencia': carga[1]})
            for campo in ('posibles', 'descartados_por_foto'):
                r[campo] = [c for c in r[campo] if not es_escombros(c)]
            r['en_duda'] = [k for k in r['en_duda'] if k != KEY]
            diagnostico.anotar('escombros_por_carga', [KEY])
            diagnostico.anotar('recoleccion_duplicada', ['recoleccion'])
            motivo = revision_publica.REGLAS['escombros_por_carga']
            r['descripcion'] = ' '.join([motivo, *(c['nombre'] + '.' for c in r['problemas'] if c['key'] != KEY)])
        elif reco:
            motivo = 'No se distingue el contenido. ¿Qué hay en las bolsas?'
            revisar_recoleccion_opaca = True
            r['problemas'].remove(reco)
            r['posibles'] = [c for c in r['posibles'] if c.get('key') != 'recoleccion']
            r['posibles'].append(dict(reco, gravedad=None, origen='foto', arbitro=None, motivo=motivo))
            if 'recoleccion' not in r['en_duda']:
                r['en_duda'].append('recoleccion')
            veri.setdefault('fuentes_en_duda', {})['recoleccion'] = list(reco.get('fuentes') or [])
            diagnostico.anotar('recoleccion_pendiente_por_material', ['recoleccion'])
            r['descripcion'] = ' '.join([motivo, *(c['nombre'] + '.' for c in r['problemas'])])
    escombros = [c for c in r['problemas'] if es_escombros(c)]
    escombros_corroborados = escombros and (revision.get('material_visible_confirmado') is True
        or any(len(_respaldo_visual(salida, c.get('key'))) >= 2 for c in escombros))
    if (escombros_corroborados and any(c.get('key') == 'recoleccion' for c in r['problemas'])
            and _sin_recoleccion_independiente(salida, revision)):
        diagnostico.anotar('recoleccion_duplicada', ['recoleccion'])
        motivo_duplicado = revision_publica.REGLAS['recoleccion_duplicada']
        r['descartados_por_foto'].extend(dict(c, motivo_descarte=motivo_duplicado)
            for c in r['problemas'] if c.get('key') == 'recoleccion')
        for campo in ('problemas', 'posibles'):
            r[campo] = [c for c in r[campo] if c.get('key') != 'recoleccion']
        r['en_duda'] = [k for k in r['en_duda'] if k != 'recoleccion']
        veri.get('fuentes_en_duda', {}).pop('recoleccion', None)
    r["verificacion_escombros"] = {
        "estado": revision.get("estado", "indeterminado"),
        "motivo": motivo, "basado_en_contexto": uso_contexto,
        "requiere_nueva_foto": not apto}
    if r.get('foto_valida') is not False:
        minimo, exacto = _recuento_bolsas(revision)
        # La ubicación puede quedar en duda aunque dos lectores vean la misma pila sin bolsas.
        conteo_observable = apto or (revision.get('estado') == 'indeterminado' and exacto is not None)
        if conteo_observable and minimo is not None:
            r['verificacion_escombros'].update(bolsas_minimo=minimo,
                                               bolsas_recuento_completo=exacto is not None)
        if apto and minimo is not None:
            from verificador import _cuenta_1_a_15
            for c in escombros:
                c['bolsas'] = _cuenta_1_a_15(exacto)
            if len(escombros) == len(r['problemas']) == 1 and not uso_contexto and minimo:
                cantidad = str(exacto) if exacto is not None else f'al menos {minimo}'
                bolsas = 'bolsa chica' if minimo == 1 else 'bolsas chicas'
                verbo = 'Se ve' if minimo == 1 else 'Se ven'
                r['descripcion'] = f'{verbo} {cantidad} {bolsas} en la vía pública.'
                if exacto is None:
                    r['descripcion'] += ' El recuento total queda por confirmar.'
                if revision.get('material_visible_confirmado') is not True:
                    r['descripcion'] += ' El contenido de las bolsas no se distingue por completo.'
    if revisar_material or lector_pendiente or material_oculto or revisar_recoleccion_opaca:
        r['verificacion_escombros']['requiere_revision'] = True
    r["hay_problema"] = bool(r["problemas"])
    r["hay_reclamo"] = bool(r["problemas"] or r["categorias_contexto"])
    r["gravedad_maxima"] = max((c.get("gravedad") or 0 for c in r["problemas"]), default=0) or None
    veri["decision_alcance"] = diagnostico.terminar(r)
    return r
