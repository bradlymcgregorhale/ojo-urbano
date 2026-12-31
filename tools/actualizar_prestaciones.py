#!/usr/bin/env python3
"""Actualiza prestaciones.json con el catálogo público de BA Colaborativa.

    python3 tools/actualizar_prestaciones.py            escribe prestaciones.json
    python3 tools/actualizar_prestaciones.py --ver      muestra los cambios y no escribe

Lee la lista pública y el detalle de cada prestación. Las que la Ciudad retiró
salen del archivo; las nuevas se agregan al final. El orden de las que ya
estaban no cambia, porque decide los empates del shortlist.
"""
import concurrent.futures
import html
import json
import pathlib
import re
import sys
import urllib.request

BASE = 'https://ncrbackend.buenosaires.gob.ar/SBA-backend/prestaciones'
HEADERS = {'Accept': 'application/json', 'nombreapp': 'SBA-FRONTEND',
           'Origin': 'https://bacolaborativa.buenosaires.gob.ar',
           'Referer': 'https://bacolaborativa.buenosaires.gob.ar/'}
DESTINO = pathlib.Path(__file__).resolve().parents[1] / 'prestaciones.json'


def leer(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=30) as respuesta:
        return json.load(respuesta)


def limpio(texto):
    texto = re.sub(r'<br\s*/?>|</?p>|</?li>', ' ', texto)
    texto = html.unescape(re.sub(r'<[^>]+>', '', texto)).replace('\xa0', ' ')
    return re.sub(r'\s+', ' ', texto).strip()


def prestacion(item):
    detalle = leer(f"{BASE}/{item['codigo']}?handled=false")
    if detalle.get('codigo') != item['codigo'] or not isinstance(detalle.get('camposObligatorios'), dict):
        raise ValueError('Respuesta inesperada: ' + item['codigo'])
    mensajes = [limpio(mensaje) for mensaje in detalle.get('mensajesInformativos') or []]
    return {
        'codigo': detalle['codigo'],
        'concepto': detalle['concepto'].strip(),
        'rubro': detalle['rubro'],
        'categoria_madre': detalle['nombreCategoriaMadre'],
        'palabras_clave': re.sub(r'\s*[\r\n]+\s*', '|', detalle.get('palabrasClave') or ''),
        # El aviso de la app BAX está en casi todas las páginas y no describe el trámite.
        'mensajes': [mensaje for mensaje in mensajes if mensaje and 'directo desde BAX' not in mensaje],
        'foto_obligatoria': detalle['camposObligatorios'].get('archivoAdjunto') is True,
        'tiene_cuestionario': detalle.get('cuestionario') is not None,
        'no_requiere_direccion': detalle.get('noRequiereDireccion') is True,
    }


if __name__ == '__main__':
    lista = leer(BASE)
    if not isinstance(lista, list) or not lista:
        raise ValueError('Catálogo vacío o inválido; se conserva el archivo anterior')
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as grupo:
        nuevas = {p['codigo']: p for p in grupo.map(prestacion, lista)}
    anteriores = json.loads(DESTINO.read_text()) if DESTINO.exists() else []
    conocidas = {p['codigo'] for p in anteriores}
    resultado = [nuevas[p['codigo']] for p in anteriores if p['codigo'] in nuevas]
    altas = sorted((p for codigo, p in nuevas.items() if codigo not in conocidas), key=lambda p: p['codigo'])
    resultado += altas
    bajas = [p for p in anteriores if p['codigo'] not in nuevas]
    cambios = [p for p in anteriores if p['codigo'] in nuevas and p != nuevas[p['codigo']]]
    print(f'prestaciones: {len(resultado)}  altas: {len(altas)}  bajas: {len(bajas)}  modificadas: {len(cambios)}')
    for p in altas:
        print(f"  + {p['codigo']} {p['concepto']}")
    for p in bajas:
        print(f"  - {p['codigo']} {p['concepto']}")
    if '--ver' in sys.argv:
        sys.exit(0)
    temporal = DESTINO.with_suffix('.json.tmp')
    temporal.write_text(json.dumps(resultado, ensure_ascii=False, indent=1) + '\n')
    temporal.replace(DESTINO)
