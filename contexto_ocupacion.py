"""Compatibilidad entre una foto y un pedido de ocupación de la vereda."""

import re
import unicodedata


_TIPO = "ocupacion_comercial"
_OBSTRUCCION = "obstruccion"
_SERVICIOS = {
    _TIPO: ("118001", "Ocupación indebida de la vereda/calzada por local comercial"),
    _OBSTRUCCION: ("118020", "Obstrucción de calle / vereda"),
}
_EXPLICITO = re.compile(r"\bocupacion\s+(?:indebida\s+)?(?:comercial|(?:por (?:un )?)?local(?: comercial)?)\b")
_EXPLICITO_EP = re.compile(r"\bocupacion\s+(?:indebida\s+)?del ep por (?:un )?local comercial\b")
_GENERICO = re.compile(r"\b(?:ocupacion(?:\s+indebida)?|uso\s+indebido)"
                       r"\s+(?:de(?:l|\s+la)?\s+)?(?:espacio\s+pu(?:blico|bilco)|vereda)\b")
_OTRO_PEDIDO = re.compile(r"\b(?:gastronom\w*|ambulantes?|manteros?|motos?|vehiculos?|"
                           r"mal estacionad\w*|retiro de|retirar|levantar)\b")
# Un deck es del área gastronómica: ese pedido no se decide entre local comercial y barrera.
_DECK = re.compile(r"\bdecks?\b")
_NEGACION = re.compile(r"\b(?:no (?:es|hay|denuncio)|sin)\s+(?:una?\s+)?$")
_DENTRO_DEL_LOCAL = re.compile(
    r"\b(?P<negado>(?:no|ni)\s+(?:(?:estan?|quedan?|se (?:ven?|encuentran?))\s+)?(?:en el )?)?"
    r"(?:(?:adentro|dentro|en el interior) (?:del local|de la vidriera)|"
    r"detras (?:del vidrio|de la vidriera)|en la vidriera|mostrador del local)\b|^vidriera$")
_CONTENEDORES = {"contenedor_desbordado", "vaciado_contenedor", "reparacion_contenedor",
                 "reposicion_contenedor", "contenedor_secos", "contenedor_humedos_lateral",
                 "contenedor_humedos_bilateral", "contenedor_sobrecargado"}
_RESIDUOS_DE_CONTENEDOR = _CONTENEDORES | {"recoleccion"}


def _normalizar(texto):
    texto = unicodedata.normalize("NFKD", texto.casefold())
    return "".join(letra for letra in texto if not unicodedata.combining(letra))


def mercaderia_visible(valor):
    if not isinstance(valor, str) or not valor.strip():
        return None
    nombre = " ".join(valor.split())[:180]
    if re.match(r"^(?:no\b|sin\b|ningun\w*\b|null\b|indeterminad\w*\b|"
                r"(?:pizarra|cartel) de precios\b|cajones de apoyo\b)", _normalizar(nombre)):
        return None
    return nombre


def mercaderia_en_interior(*descripciones):
    return any(not ubicacion.group("negado")
               for texto in descripciones if isinstance(texto, str)
               for ubicacion in _DENTRO_DEL_LOCAL.finditer(_normalizar(texto.strip())))


def _pide_ocupacion(contexto, *, prueba=False, pedido_mixto=False):
    texto = _normalizar(contexto)
    if _DECK.search(texto):
        return False
    explicito = _EXPLICITO.search(texto)
    if prueba and explicito is None:
        explicito = _EXPLICITO_EP.search(texto)
    pedido = explicito or _GENERICO.search(texto)
    return (pedido is not None and not _NEGACION.search(texto[:pedido.start()])
            and ((pedido_mixto and explicito is not None) or not _OTRO_PEDIDO.search(texto)))


def aplicar(publica, contexto, *, respaldo_previo=False):
    """Propone el servicio del vecino según lo que la foto permite verificar."""
    prueba = publica.get("modo") == "prueba"
    pedido_mixto = False
    if prueba:
        claves = {c["key"] for c in publica.get("categorias_contexto", []) if c.get("key")}
        pedido_mixto = _TIPO in claves and bool(claves - _SERVICIOS.keys())
    if not _pide_ocupacion(contexto, prueba=prueba, pedido_mixto=pedido_mixto):
        return

    problemas = {c.get("key") for c in publica.get("problemas", [])}
    barrera_para_el_pedido = publica.get("foto_valida") is False and any(
        c.get("key") == _OBSTRUCCION and (c.get("fuentes") or 0) >= 2
        and (c.get("motivo_descarte") or "").startswith("la foto no corresponde")
        for c in publica.get("descartados_por_foto", [])
    )
    elementos = {c.get("key") for c in publica.get("elementos_detectados", [])}
    respaldos = {c.get("respaldo_visual") for c in publica.get("categorias_contexto", [])
                 if c.get("key") == _TIPO or str(c.get("codigo")) == _SERVICIOS[_TIPO][0]}
    sin_respaldo_ocupacion = (pedido_mixto and "compatible" not in respaldos
                             and bool(respaldos & {"contradice", "neutral"}))
    ocupaciones_visibles = problemas & _SERVICIOS.keys()
    if barrera_para_el_pedido:
        ocupaciones_visibles.add(_OBSTRUCCION)
    if sin_respaldo_ocupacion:
        ocupaciones_visibles &= {c.get("key") for c in publica["categorias_contexto"]
                                if c.get("respaldo_visual") == "compatible"}
    foto_rechazada = (publica.get("evaluacion_foto") or {}).get("rechazada")
    indicio_de_venta = any(
        c.get("key") == _TIPO and not c.get("anulada_por")
        and mercaderia_visible(c.get("mercaderia_visible"))
        for modelo in publica.get("modelos", []) for c in modelo.get("categorias", [])
    )
    solo_contenedor = (bool((problemas | elementos) & _CONTENEDORES)
                       and problemas <= _RESIDUOS_DE_CONTENEDOR)
    servicios = []
    if foto_rechazada:
        estado, motivo = "sin_evidencia", "La foto no permite ver bien el lugar del reclamo."
    elif ocupaciones_visibles:
        servicios = [key for key in _SERVICIOS if key in ocupaciones_visibles]
        estado, motivo = "compatible", "La foto muestra qué ocupa la vereda."
    elif (publica.get("foto_valida") is False
          or ("contradice" in respaldos and (sin_respaldo_ocupacion or _TIPO not in problemas))):
        estado, motivo = "no_corresponde", "La foto no coincide con el pedido de ocupación de la vereda."
    elif sin_respaldo_ocupacion:
        estado, motivo = "sin_evidencia", "En la foto no se alcanza a ver la ocupación de la vereda."
    elif solo_contenedor:
        estado, motivo = "no_corresponde", "La foto muestra un contenedor. No se ve la ocupación reportada."
    elif indicio_de_venta or (prueba and respaldo_previo and publica.get("analisis_estado") == "completo"):
        servicios = [_TIPO]
        estado = "compatible"
        motivo = "Lo que se ve en la vereda es compatible con el pedido de ocupación."
    else:
        estado, motivo = "sin_evidencia", "En la foto no se alcanza a ver la ocupación de la vereda."

    servicio = servicios[0] if servicios else _TIPO
    codigo, nombre = _SERVICIOS[servicio]
    publica["reclamo_foto"] = {
        "key": servicio, "codigo": codigo, "servicios": servicios, "estado": estado, "motivo": motivo,
    }
    if servicio not in problemas and not any(
        c.get("key") == servicio or str(c.get("codigo")) == codigo
        for c in publica.get("categorias_contexto", [])
    ):
        categoria = {
            "key": servicio, "nombre": nombre,
            "respaldo_visual": {"compatible": "compatible", "no_corresponde": "contradice",
                                "sin_evidencia": "neutral"}[estado],
            "fuentes": 0,
        }
        publica["categorias_contexto"] = [*(publica.get("categorias_contexto") or []), categoria]
    publica["hay_reclamo"] = True
    compatible = bool(servicios)
    adicionales = []
    propuesta = publica.get("solicitudes_sugeridas") or {}
    if (publica.get("modo") == "prueba" and publica.get("foto_valida") is True
            and propuesta.get("estado") in {"propuesta", "pendiente"}):
        otros_candidatos = set(propuesta.get("candidatos", [])) - _SERVICIOS.keys()
        adicionales = [c for c in publica.get("categorias_contexto", [])
                       if c.get("respaldo_visual") == "compatible" and c.get("key") in otros_candidatos]
    sugeridos = list(dict.fromkeys([*servicios, *(c["key"] for c in adicionales)]))
    publica["solicitudes_sugeridas"] = {
        "estado": "propuesta" if sugeridos else "requiere_contexto",
        "servicios": sugeridos,
        "candidatos": sugeridos or [_TIPO],
        "requiere_confirmacion": True,
        "motivo": "Revisá los servicios solicitados que respalda la foto." if adicionales else motivo,
    }
    publica["conclusion"] = {
        "estado": "por_texto",
        "categorias": ([{"key": key, "nombre": _SERVICIOS[key][1]} for key in servicios or [_TIPO]]
                       + [{"key": c["key"], "nombre": c["nombre"]} for c in adicionales]),
        "requiere_revision": not compatible or any(key not in problemas for key in servicios),
        "texto": motivo,
    }
