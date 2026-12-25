#!/usr/bin/env python3
"""Ojo Urbano: API de clasificación de fotos de incidencias urbanas.

Un modelo propio (embeddings CLIP + DINOv2 + SigLIP2 con cabezal de regresión
logística multi-etiqueta, entrenado con miles de fotos reales etiquetadas a
mano) clasifica la foto localmente. Si hay una OPENROUTER_API_KEY configurada,
varios modelos de visión (tres por defecto) verifican el resultado de forma
independiente, y lo que ve una sola fuente queda como "posible" en vez de
confirmarse. El contexto que escribe el vecino puede sostener un reclamo por
sí solo cuando la foto no sirve (ver verificador.py).

Uso:
    pip install -r requirements.txt
    cp .env.example .env   # completar OPENROUTER_API_KEY (opcional)
    python servidor.py

Abrí http://127.0.0.1:8080 y arrastrá una foto, o usá POST /clasificar.
La primera ejecución descarga los modelos de embeddings (varios GB).
"""
import asyncio
import collections
import concurrent.futures
import hashlib
import hmac
import io
import ipaddress
import json
import math
import os
import re
import secrets
import threading
import time
from pathlib import Path

# carga .env si existe (sin dependencias extra)
_env = Path(__file__).resolve().parent / ".env"
if _env.exists():
    for linea in _env.read_text().splitlines():
        linea = linea.strip()
        if linea and not linea.startswith("#") and "=" in linea:
            k, _, v = linea.partition("=")
            os.environ.setdefault(k.strip(), v.strip())

import joblib
import numpy as np
import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse
from PIL import Image, ImageOps
from sentence_transformers import SentenceTransformer

import verificador
import comparador
import contexto_ocupacion
import patentes
import vehiculo
import vehiculo_lote
import modos_analisis as modos
import prueba_completo
from typing import Any
import revision_escombros_publica as revision_publica
import politica_escombros
import evaluacion_foto
import revision_omisiones
import revision_fragmentos
import revision_ramas
import revision_cordon
import revision_vereda
import observaciones_higiene
import prioridad
import especialista_contenedores

AQUI = Path(__file__).resolve().parent
MODELO = AQUI / "model.joblib"
CATEGORIAS = json.loads((AQUI / "categorias.json").read_text())
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8080"))
UMBRAL = float(os.environ.get("UMBRAL", "0.5"))
GRAV_MAX = 5
# Versión del contrato de la respuesta. Se sube cuando cambia el SIGNIFICADO de
# un campo que ya existía, no cuando se agrega uno nuevo. v2: hay_problema pasó
# a incluir lo que sostiene solo el texto del vecino, problemas dejó de ser
# solo visual, apareció "contexto_vecinal" como fuente, y el árbitro dejó de
# confirmar hallazgos de una sola fuente. v3: la respuesta viene resumida (los
# modelos de visión en "modelos", sin el ranking completo del modelo local ni
# los campos repetidos); el volcado entero se pide con ?detalle=1. v4: el
# modelo local desaparece de la respuesta (sigue ejecutándose y contando como
# fuente del consenso, pero su voto no se publica); no hay más ?detalle=1;
# "fuentes" pasa a ser un conteo; hay_problema vuelve a significar problema
# CONFIRMADO (hay_problema == bool(problemas)) y hay_reclamo expresa "el
# vecino pide algo aunque la foto no lo confirme"; el contexto del vecino no
# se devuelve nunca; ?verificar=0 responde degradado en vez de publicar el
# modelo local. Ver README, "Cambios de contrato".
VERSION_API = "13"
CONTENEDORES_ESPECIALISTA = bool(especialista_contenedores.MODELO) and (
    os.environ.get("CONTENEDORES_ESPECIALISTA", "0").lower() in ("1", "true", "si"))

# Límites de abuso. Clasificar una foto cuesta 25-60 s de CPU y varias
# llamadas pagas a OpenRouter (una por verificador, tres por defecto, más el
# árbitro y el encaminamiento por texto cuando hacen falta), así que el
# endpoint no puede quedar abierto sin techo.
MAX_BYTES = int(os.environ.get("MAX_BYTES", str(10 * 1024 * 1024)))
MARGEN_MULTIPART = 64 * 1024  # boundaries, headers y contexto encima de la foto
# Tope del contexto vecinal (#206): una conversación corta con la dirección y
# lo que el vecino contó; a 500 se cortaba justo donde empezaba lo útil.
CONTEXTO_MAX = 2000
MAX_PIXELES = int(os.environ.get("MAX_PIXELES", str(25_000_000)))
CONCURRENCIA = max(1, int(os.environ.get("CONCURRENCIA", "1")))
# Techo global de fotos verificadas por día (0 = sin techo). El límite por IP
# no alcanza solo: detrás de un proxy todos comparten IP, y un atacante
# distribuido usa muchas. Esto acota el gasto pase lo que pase.
CUOTA_DIARIA = int(os.environ.get("CUOTA_DIARIA", "500"))
MOTIVO_CUOTA = "cuota diaria de verificación agotada"
RATE_LIMITE = int(os.environ.get("RATE_LIMITE", "60"))  # 0 = sin límite
RATE_VENTANA = int(os.environ.get("RATE_VENTANA", "3600"))
# Fusión escombros: el modelo local (entrenado con fotos reales etiquetadas a
# mano de esta ciudad) distingue escombros embolsados donde los modelos de
# visión generalistas no llegan (medido: 7 modelos, 2 rúbricas y 2
# resoluciones = 0 detecciones en fotos nocturnas donde el local da >=0.95;
# y el local a ese umbral acertó 43/43 contra la etiqueta humana). Regla
# acotada a ESA única categoría; ver procesar().
# DOS NIVELES (2026-08-22): el cabezal de escombros se reentrenó con 1000 fotos
# nuevas etiquetadas a mano (bolsa-negra: positivos + negativos duros), subiendo
# el AUC plegado 0.945->0.959 y sacando R011 de 0.197 a 0.742. En vez de bajar
# el umbral confiado (que aflojaba el FP: 0.09->0.14 medido), se mantiene el
# nivel CONFIADO (>=0.95 con reco<=0.2) y se agrega un nivel de RESCATE
# (>=0.70 con reco<=0.1, ambivalencia MÁS estricta) para el borderline que
# pidió el dueño — rescata R011 (esc 0.742, reco 0.021) sin el FP del gate
# plano (recomendación de codex). Ambos niveles conservan los guardias: los VLM
# confirman la PILA (rec is not None) y la poda confirmada bloquea. R015
# (reco 1.000) queda afuera, correcto. La verificación por VLM del ESCOMBROS
# no se usa: techo probado (contestan basura_comun aun en los TP).
FUSION_ESCOMBROS = os.environ.get(
    "FUSION_ESCOMBROS", "1").strip().lower() not in ("0", "false", "no")
FUSION_ESCOMBROS_UMBRAL = float(os.environ.get("FUSION_ESCOMBROS_UMBRAL", "0.95"))
FUSION_ESCOMBROS_RECO_BAJA = float(os.environ.get("FUSION_ESCOMBROS_RECO_BAJA", "0.2"))
FUSION_ESCOMBROS_UMBRAL_RESCATE = float(os.environ.get("FUSION_ESCOMBROS_UMBRAL_RESCATE", "0.70"))
FUSION_ESCOMBROS_RECO_RESCATE = float(os.environ.get("FUSION_ESCOMBROS_RECO_RESCATE", "0.1"))
API_TOKEN = os.environ.get("API_TOKEN", "").strip()
CACHE_MAX = int(os.environ.get("CACHE_MAX", "128"))
# Cola de espera por el cupo: en vez de rebotar con 503 apenas hay otra foto
# en proceso, un pedido espera su turno un rato acotado. La espera máxima más
# el trabajo (25-60 s) tiene que quedar bajo el techo de ~100 s del proxy
# (Cloudflare corta la conexión del cliente); los que no entran en la cola o
# se cansan de esperar siguen recibiendo 503, ahora con Retry-After.
# COLA_MAX acota la memoria retenida (cada pedido en espera guarda su foto:
# COLA_MAX x MAX_BYTES con los defaults son ~30 MB, no los ~600 MB que hacían
# inviable la deduplicación en vuelo que se sacó en su momento).
COLA_MAX = max(0, int(os.environ.get("COLA_MAX", "3")))
ESPERA_CUPO = max(0, int(os.environ.get("ESPERA_CUPO", "30")))
# Trabajos asíncronos: POST /trabajos devuelve un id al instante y el cliente
# consulta GET /trabajos/{id} (o /trabajos?id=...) hasta que esté listo. Es la
# vía para lotes de varias fotos: la sincrónica obliga a sostener la conexión
# los 25-60 s de trabajo y el proxy la corta a los ~100 s, así que la
# profundidad de cola real queda atada a ese techo; acá la conexión se suelta
# al toque y la espera vive en el servidor. Los pedidos sincrónicos tienen
# PRIORIDAD sobre los trabajos encolados al asignar el cupo: un lote grande no
# puede dejar sin servicio al que espera con la conexión abierta (a lo sumo lo
# demora un trabajo ya en curso).
TRABAJOS_MAX = max(1, int(os.environ.get("TRABAJOS_MAX", "10")))
# Techo por IP de trabajos pendientes: sin esto, un solo cliente llena los
# TRABAJOS_MAX lugares sin sostener ni una conexión. La página pública manda
# de a pocos y reintenta sola, así que un techo chico no la rompe.
TRABAJOS_POR_IP = max(1, int(os.environ.get("TRABAJOS_POR_IP", "4")))
# Cuánto puede esperar un trabajo en cola antes de darse por vencido, y cuánto
# se retiene el resultado terminado para que el cliente lo pase a buscar.
TRABAJO_ESPERA = max(60, int(os.environ.get("TRABAJO_ESPERA", "900")))
TRABAJO_TTL = max(60, int(os.environ.get("TRABAJO_TTL", "1800")))
# Techo de resultados terminados retenidos (además del TTL): sin él, un
# goteo sostenido de trabajos acumula registros más rápido de lo que vencen.
TRABAJOS_LISTOS_MAX = max(1, int(os.environ.get("TRABAJOS_LISTOS_MAX", "200")))
# Solo con esto activo se cree el X-Forwarded-For; si no, cualquiera podría
# falsear su IP y saltarse el límite de tasa poniendo un header.
CONFIAR_PROXY = os.environ.get("CONFIAR_PROXY", "").strip().lower() not in (
    "", "0", "false", "no")

# Pillow, entre MAX_IMAGE_PIXELS y el doble, solo avisa y sigue decodificando:
# una imagen bomba de pocos KB se convierte en cientos de MB de RGB.
Image.MAX_IMAGE_PIXELS = MAX_PIXELES

if not MODELO.exists():
    raise SystemExit("Falta model.joblib junto a servidor.py")

# Un solo proceso puede tener el modelo de visión (~4-5 GB) cargado a la vez.
# Si otro proceso ya lo tiene (un servidor viejo, un script de embedding), lo
# terminamos y tomamos su lugar: dos copias a la vez hacían swapear la Mac
# hasta colgarla. Ver guard_modelo.py. Es una OPTIMIZACIÓN, no un requisito:
# best-effort, nunca debe impedir que arranque el server (p.ej. en el box de
# producción, donde hay un solo proceso y el candado no hace falta).
try:
    import guard_modelo
    guard_modelo.adquirir_singleton()
except Exception as _e:
    print(f"guard_modelo no aplicado, sigo sin candado: {_e}")

bundle = joblib.load(MODELO)
clf = bundle["clf"]
clases = list(bundle.get("classes") or clf.classes_)
sev_model = bundle.get("sev_model")
combo = bundle.get("embed_model", "clip-ViT-B-32").lower()

print("Cargando CLIP (la primera vez se descarga)...")
clip = SentenceTransformer("clip-ViT-B-32")

_dino, _siglip = {}, {}


def dino_vec(img):
    if not _dino:
        import torch
        from transformers import AutoImageProcessor, AutoModel
        print("Cargando facebook/dinov2-base...")
        _dino["torch"] = torch
        _dino["proc"] = AutoImageProcessor.from_pretrained("facebook/dinov2-base")
        _dino["model"] = AutoModel.from_pretrained("facebook/dinov2-base").eval()
    with _dino["torch"].no_grad():
        out = _dino["model"](**_dino["proc"](images=img, return_tensors="pt"))
    v = out.pooler_output[0].numpy().astype(np.float32)
    return v / (np.linalg.norm(v) + 1e-8)


def siglip_vec(img):
    if not _siglip:
        import torch
        from transformers import AutoModel, AutoProcessor
        nombre = "google/siglip2-so400m-patch14-384"
        dev = "mps" if torch.backends.mps.is_available() else "cpu"
        # SigLIP2-so400m en fp16 sobre MPS: ~2 GB MENOS de memoria (es el modelo
        # más pesado del stack) sin mover las features que el cabezal fp32
        # espera — parity medida en 4 fotos: coseno 0.99998+, escombros y
        # reparacion idénticos a 3 decimales. En CPU se queda en fp32 (fp16 en
        # CPU es lento y poco soportado).
        dt = torch.float16 if dev == "mps" else torch.float32
        print(f"Cargando {nombre} ({dt})...")
        _siglip["torch"] = torch
        _siglip["dev"] = dev
        _siglip["dtype"] = dt
        _siglip["proc"] = AutoProcessor.from_pretrained(nombre)
        _siglip["model"] = AutoModel.from_pretrained(nombre, torch_dtype=dt).to(dev).eval()
    with _siglip["torch"].no_grad():
        inp = _siglip["proc"](images=img, return_tensors="pt").to(_siglip["dev"])
        if _siglip["dtype"] == _siglip["torch"].float16:
            inp = {k: (v.half() if v.is_floating_point() else v)
                   for k, v in inp.items()}
        v = _siglip["model"].get_image_features(**inp)
        # transformers >= 5 devuelve un ModelOutput; antes, el tensor directo
        if not _siglip["torch"].is_tensor(v):
            v = v.pooler_output
        v = v[0].float().cpu().numpy().astype(np.float32)
    return v / (np.linalg.norm(v) + 1e-8)


def _liberar_transitorio():
    """Libera los tensores intermedios de MPS y fuerza gc tras cada foto. No
    descarga el modelo (eso lo cuida guard_modelo); baja el PICO de memoria por
    request, que es lo que apretaba la memoria en ejecuciones por lotes."""
    import gc
    gc.collect()
    t = _siglip.get("torch") or _dino.get("torch")
    if t is not None and t.backends.mps.is_available():
        t.mps.empty_cache()


def caracteristicas(img):
    partes = [clip.encode([img], convert_to_numpy=True, normalize_embeddings=True)[0]]
    if "dinov2" in combo:
        partes.append(dino_vec(img))
    if "siglip" in combo:
        partes.append(siglip_vec(img))
    v = np.concatenate(partes).reshape(1, -1)
    _liberar_transitorio()
    return v


def nombre_de(k):
    return CATEGORIAS.get(k, {}).get("nombre", k)


def clasificar_local(img):
    feats = caracteristicas(img)
    proba = clf.predict_proba(feats)[0]
    # pliega las clases sinónimas del modelo a su categoría canónica (max score)
    agg = {}
    for k, p in zip(clases, proba):
        ck = verificador.FOLD_LOCAL.get(k, k)
        agg[ck] = max(agg.get(ck, 0.0), float(p))
    ranking = sorted(agg.items(), key=lambda x: -x[1])
    fmt = lambda lst: [{"key": k, "nombre": nombre_de(k), "score": round(s, 4)}
                       for k, s in lst]
    predichas = [p for p in ranking if p[1] >= UMBRAL] or ranking[:1]

    gravedad = None
    if sev_model is not None:
        raw = float(sev_model.predict(feats)[0])
        # piso, no redondeo: 2.51 es gravedad 2, no 3
        gravedad = {"value": int(min(GRAV_MAX, max(1, math.floor(raw)))), "raw": round(raw, 2)}

    mixtos = bundle.get("escombros_mixtos")
    score_mixto = (float(mixtos.predict_proba(
        clf.named_steps["standardscaler"].transform(feats))[0, 1])
        if mixtos is not None else None)

    return {
        "predichas": fmt(predichas),
        "top5": fmt(ranking[:5]),
        "probabilidades": fmt(ranking),
        "gravedad": gravedad,
        "umbral": UMBRAL,
        "revision_material": bundle.get("revision_material"),
        "revision_contenedores": bundle.get("revision_contenedores"),
        "escombros_mixtos": round(score_mixto, 4) if score_mixto is not None else None,
    }


_pedidos = collections.defaultdict(collections.deque)  # ip -> timestamps
_cache = collections.OrderedDict()                    # huella -> respuesta
# La caché la escribe el HILO del pipeline al terminar (no la corrutina del
# pedido: si el cliente aborta, la corrutina muere y el resultado se
# perdería, que era exactamente lo que pasaba con el patrón abortar+reintentar
# del demo). La leen el event loop y los hilos: siempre bajo lock.
_cache_lock = threading.Lock()
# Colas FIFO de espera por el cupo. Solo las toca el event loop (un único
# hilo), por eso una deque pelada sin lock alcanza y la justicia FIFO no
# tiene carreras. Son dos carriles: _cola para pedidos sincrónicos (que
# sostienen la conexión y no pueden esperar mucho) y _cola_trab para los
# trabajos asíncronos. El carril sincrónico tiene prioridad: mientras haya
# un sincrónico formado, ningún trabajo encolado toma el cupo.
_cola = collections.deque()
_cola_trab = collections.deque()
# El cupo lo suelta el HILO cuando termina de verdad, no la corrutina que lo
# espera: cancelar un await NO corta el thread, así que soltarlo ahí dejaría
# entrar pedidos nuevos mientras el pipeline anterior sigue quemando CPU.
_cupos = threading.BoundedSemaphore(CONCURRENCIA)
# Techo de última instancia. El deadline de verificador.py acota las lecturas
# HTTP, pero no TODO se puede interrumpir desde afuera: la resolución DNS, por
# ejemplo, pasa adentro de la conexión y no hay forma de cortarla. Si alguna
# vez un hilo queda trabado igual, el cupo tomado dejaría el servicio en 503
# permanente, que es exactamente el incidente que ya pasó una vez. Pasado este
# techo el trabajo se da por PERDIDO y se devuelve su cupo: el hilo sigue vivo
# (a un hilo de Python no se lo puede matar), pero el servicio se recupera.
# Piso de 120 s: una clasificación normal tarda 25-60 s, así que un techo más
# bajo declararía perdidos trabajos sanos, pasaría de CONCURRENCIA y llenaría
# la reserva sin que hubiera fallado nada.
TECHO_TRABAJO = max(120, int(os.environ.get("TECHO_TRABAJO", "600")))
# Los hilos perdidos no pueden quedarse con los workers, o el próximo pedido
# esperaría por uno libre en vez de ejecutar. Se deja lugar para unos cuantos.
ABANDONO_MAX = max(1, int(os.environ.get("ABANDONO_MAX", "4")))
_perdidos = {"vivos": 0, "total": 0, "lock": threading.Lock()}
# Tantos hilos como cupos: con el semáforo de admisión, un trabajo aceptado
# siempre encuentra un worker libre y no se queda encolado.
_pool = concurrent.futures.ThreadPoolExecutor(
    max_workers=CONCURRENCIA + ABANDONO_MAX, thread_name_prefix="ojo")
_cuota = {"dia": None, "usadas": 0}
_cuota_lock = threading.Lock()


def _hay_cuota():
    """Consume una unidad del techo diario global de verificaciones pagas."""
    if CUOTA_DIARIA <= 0:
        return True
    hoy = time.strftime("%Y-%m-%d", time.gmtime())
    with _cuota_lock:
        if _cuota["dia"] != hoy:
            _cuota["dia"], _cuota["usadas"] = hoy, 0
        if _cuota["usadas"] >= CUOTA_DIARIA:
            return False
        _cuota["usadas"] += 1
        return True


def _red_cliente(ip):
    """La clave del límite por IP. En IPv6 es la red /64: una sola conexión
    recibe una /64 entera y, contada por dirección, cada pedido estrenaría
    su propio cupo."""
    try:
        direccion = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if direccion.version == 6 and direccion.ipv4_mapped is None:
        return str(ipaddress.ip_network(f"{direccion}/64", strict=False).network_address) + "/64"
    return ip


def _ip_cliente(request):
    if CONFIAR_PROXY:
        reenviada = request.headers.get("x-forwarded-for", "")
        if reenviada:
            return _red_cliente(reenviada.split(",")[0].strip())
    return _red_cliente(request.client.host) if request.client else "?"


def _purgar_pedidos(ahora):
    """Saca las IPs que ya salieron de la ventana.

    Sin esto, una IP que pega una sola vez deja su entrada para siempre y el
    diccionario crece sin techo ante un ataque distribuido.
    """
    viejas = [ip for ip, cola in _pedidos.items()
              if not cola or ahora - cola[-1] > RATE_VENTANA]
    for ip in viejas:
        del _pedidos[ip]


def _permitir(ip, tope=None):
    """Ventana deslizante por IP. Devuelve (permitido, espera_en_segundos).

    Cuando NO alcanza, la espera es cuánto falta para que el pedido más viejo
    salga de la ventana: es el momento exacto en que vuelve a haber lugar, y
    viaja como Retry-After. Sin ese dato el cliente solo puede adivinar, y
    reintentar a ciegas contra un 429 es justo lo que satura el servicio.
    """
    tope = RATE_LIMITE if tope is None else tope
    if tope <= 0:
        return True, 0
    ahora = time.monotonic()
    if len(_pedidos) > 1024:
        _purgar_pedidos(ahora)
    cola = _pedidos[ip]
    while cola and ahora - cola[0] > RATE_VENTANA:
        cola.popleft()
    if len(cola) >= tope:
        return False, max(1, math.ceil(RATE_VENTANA - (ahora - cola[0])))
    cola.append(ahora)
    return True, 0


async def _leer_acotado(archivo):
    """Lee el upload en trozos y aborta apenas pasa el límite de bytes."""
    trozos, total = [], 0
    while True:
        trozo = await archivo.read(65536)
        if not trozo:
            break
        total += len(trozo)
        if total > MAX_BYTES:
            raise HTTPException(
                413, f"la foto supera el límite de {MAX_BYTES // (1024 * 1024)} MB")
        trozos.append(trozo)
    return b"".join(trozos)


# Los únicos formatos que se decodifican. Sin esta lista Pillow elige el
# decodificador por el contenido y un desconocido alcanza los de EPS, PSD,
# TIFF y el resto con bytes armados a medida.
# MPO (la foto doble de algunos celulares) entra por el decodificador JPEG;
# no tiene uno propio que nombrar acá.
FORMATOS_FOTO = ("JPEG", "PNG", "WEBP")


def _abrir_imagen(datos):
    """Abre la foto rechazando bombas de descompresión antes de decodificarla.

    Image.open solo lee la cabecera, así que las dimensiones se controlan
    ANTES del convert(), que es el que materializa la imagen entera en RAM.
    El corte es en el mismo umbral en el que Pillow apenas avisaría, así que
    el warning queda cubierto sin tocar el filtro global de warnings (que no
    sería seguro de mutar ahora que esto se ejecuta en un hilo aparte).
    """
    demasiado = f"la foto supera los {MAX_PIXELES // 1_000_000} megapíxeles"
    try:
        img = Image.open(io.BytesIO(datos), formats=FORMATOS_FOTO)
        ancho, alto = img.size
        if ancho * alto > MAX_PIXELES:
            raise HTTPException(400, demasiado)
        # Las fotos de celular suelen venir acostadas, con la rotación solo
        # anotada en el EXIF. convert() entrega los píxeles crudos y pierde
        # esa anotación: sin este paso, los modelos ven la escena (y las
        # patentes) de costado.
        img = ImageOps.exif_transpose(img)
        return img.convert("RGB")
    except HTTPException:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        # Pillow ya la frena solo por encima del doble de MAX_IMAGE_PIXELS
        raise HTTPException(400, demasiado)
    except Exception:
        raise HTTPException(400, "no pude leer la imagen")


def _cacheable(respuesta):
    """Un resultado degradado por algo transitorio no se guarda.

    Si se cachea una respuesta hecha con la cuota diaria agotada (o con los
    verificadores caídos), esa foto queda devuelta sin verificar para siempre,
    incluso al día siguiente con cuota nueva.
    """
    if respuesta.get("tipo") == "vehiculo_lote":
        # Lleva las fotos de salida: son varios MB por respuesta.
        return False
    if respuesta.get("tipo") == "comparacion":
        # /comparar: un veredicto que se apoyó en menos lecturas de las
        # previstas (lector o árbitro caídos) no se guarda.
        return not respuesta.get("fallo")
    if respuesta.get("modo") == "alto" and "etapa_fallida" in (respuesta.get("analisis_limitaciones") or ()):
        return False
    if respuesta.get("modo") == "prueba" and respuesta.get("analisis_estado") != "completo":
        return False
    if respuesta.get("modo") in ("bajo", "medio") and respuesta.get("analisis_estado") == "parcial":
        return False
    veri = respuesta.get("detalle", {}).get("verificacion", {})
    if veri.get('revision_ramas_fallo'):
        return False
    if (veri.get("inventario_contenedores") or {}).get("fallo"):
        return False
    if veri.get("activa"):
        if any(not v.get("ok") for v in veri.get("verificadores") or []):
            return False
        # La segunda mirada de escombros falló en alguna llamada: el "no
        # confirmado" puede ser un corte transitorio, no un veredicto.
        if (veri.get("segunda_mirada") or {}).get("fallo"):
            return False
        if (veri.get("revision_fragmentos") or {}).get("fallo"):
            return False
        if (veri.get("alcance_escombros") or {}).get("fallo"):
            return False
        if (veri.get("contexto_obra_servicios") or {}).get("fallo"):
            return False
        # Ídem la de la base del contenedor: un fallo de red ahí puede dejar
        # pasar un voluminoso que la pasada completa habría retirado.
        if (veri.get("segunda_mirada_base") or {}).get("fallo"):
            return False
        # Ídem la del daño del contenedor.
        if (veri.get("segunda_mirada_dano") or {}).get("fallo"):
            return False
        if (veri.get("segunda_mirada_relacion") or {}).get("fallo"):
            return False
        if (veri.get("segunda_mirada_secos") or {}).get("fallo"):
            return False
        # Ídem la del volcado.
        if (veri.get("segunda_mirada_volcado") or {}).get("fallo"):
            return False
        # Una repregunta con fallo de red: el "no confirmado" puede ser un
        # corte transitorio, no un veredicto.
        if any(r.get("fallo") for r in veri.get("repreguntas") or []):
            return False
        # Ídem la mirada dirigida del subtipo.
        if (veri.get("segunda_mirada_subtipo") or {}).get("fallo"):
            return False
        # Ídem el chequeo de los postes citados: si falló, el "nadie los ve"
        # puede ser un corte de red y no un veredicto.
        if (veri.get("segunda_mirada_postes") or {}).get("fallo"):
            return False
        # Ídem la firma de identidad del voluminoso.
        if (veri.get("segunda_mirada_voluminoso") or {}).get("fallo"):
            return False
        # Ídem la mirada dirigida del desborde.
        if (veri.get("segunda_mirada_desborde") or {}).get("fallo"):
            return False
        # Ídem el veto de presencia del contenedor.
        if (veri.get("segunda_mirada_presencia") or {}).get("fallo"):
            return False
        # Ídem el veto de presencia por clave (el contenedor fantasma).
        if any(d.get("fallo") for d in
               (veri.get("segunda_mirada_presencia_clave") or {}).values()):
            return False
        # Con árbitro configurado, que queden categorías en duda significa que
        # el arbitraje falló o quedó incompleto (respondió sin decidirlas
        # todas). Cachearlo congela ese resultado a medio hacer para siempre.
        # EXCEPTO las claves de PRESENCIA: esas no se arbitran nunca (un
        # contenedor visto por una sola fuente queda en duda POR DISEÑO, es
        # su estado final) y no deben volver incacheable cada foto donde un
        # solo modelo vio un contenedor.
        if verificador.arbitro_activo() and [k for k in respuesta.get("en_duda") or []
                                    if k not in verificador.PRESENCIA]:
            return False
        # El encaminamiento del reclamo por texto falló: la respuesta puede
        # ser un falso "no hay problema" por un corte transitorio.
        if veri.get("ruteo_contexto_fallo"):
            return False
        arbitro = veri.get("arbitro")
        return not (arbitro and not arbitro.get("ok"))
    # Sin clave o apagado por parámetro el resultado es estable; por cuota no.
    return veri.get("motivo") != MOTIVO_CUOTA


def _cache_leer(huella):
    with _cache_lock:
        respuesta = _cache.get(huella)
        if respuesta is not None:
            _cache.move_to_end(huella)
        return respuesta


def _cache_guardar(huella, respuesta):
    if CACHE_MAX <= 0 or not _cacheable(respuesta):
        return
    with _cache_lock:
        _cache[huella] = respuesta
        _cache.move_to_end(huella)
        while len(_cache) > CACHE_MAX:
            _cache.popitem(last=False)


def _traza_cache(respuesta, pedido=None):
    origen = respuesta.get('consumo_api')
    if origen is None:
        return respuesta
    return dict(respuesta, consumo_api={
        'pedido': pedido or secrets.token_hex(12),
        'intentos': 0,
        'origen_cache': origen['pedido'],
    })


def _calidad_segura(img):
    try:
        return verificador.calidad_foto(img)
    except Exception:
        return None


def _corroborar_reciclables(img):
    import revision_reciclables
    return revision_reciclables.corroborar(img, _dino.get("model"))


def _procesar_prueba(img, local, perfil, verificar, contexto):
    confirmadas, dudas, lector = {}, {}, None
    if verificar:
        confirmadas, dudas, lector = prueba_completo.clasificar(
            img, local, CATEGORIAS, perfil.verificadores, contexto=contexto,
            corroborar_reciclables=_corroborar_reciclables)
    fuentes_para_herraje = lector.pop('_fuentes_para_herraje', []) if lector else []
    elementos, problemas = [], []
    for key, fuentes in confirmadas.items():
        entrada = {'key': key, 'nombre': nombre_de(key), 'fuentes': fuentes, 'gravedad': None}
        if key == 'retiro_muebles':
            entrada['objeto_tipo'] = lector.get('objeto_tipo')
            entrada['objetos'] = lector.get('objetos', [])
            entrada['objeto_cant'] = lector.get('objeto_cant')
        (elementos if key in verificador.PRESENCIA else problemas).append(entrada)
    posibles = [{'key': k, 'nombre': nombre_de(k), 'fuentes': [perfil.verificadores[0]],
                 'origen': 'foto', 'motivo': e} for k, e in dudas.items()]
    salida = {'version': VERSION_API,
              'problemas': problemas, 'elementos_detectados': elementos,
              'posibles': posibles, 'en_duda': list(dudas), 'categorias_contexto': [],
              'descartados_por_foto': [], 'foto_valida': None,
              'foto_valida_estado': 'no_evaluado' if contexto else 'sin_contexto',
              'descripcion': ', '.join(c['nombre'] for c in problemas) or None,
              'calidad_foto': _calidad_segura(img), 'detalle': {'modelo_local': local,
                  'verificacion': {'activa': lector is not None,
                                   'verificadores': [lector] if lector is not None else []}}}
    if lector and lector.get('semaforo'):
        salida['semaforo'] = lector['semaforo']
    if lector and lector.get('cartel_recoleccion_programada'):
        salida['recoleccion_programada'] = {'visible': True, 'evidencia': lector['cartel_recoleccion_programada']}
    recuento = lector.get('recuento_escombros') if lector else None
    if recuento is not None:
        salida['verificacion_escombros'] = recuento
        minimo = recuento['bolsas_minimo']
        if recuento['bolsas_recuento_completo'] and minimo <= verificador.CUENTA_MAX:
            for problema in problemas:
                if problema['key'] == 'retiro_escombros':
                    problema['bolsas'] = minimo
    salida = revision_ramas.revisar(img, salida, perfil)
    if contexto and lector is not None:
        _pedidos_prueba(salida, lector.get('pedidos', {}))
    vehiculos = [p for p in salida['problemas'] if p['key'] in verificador.PATENTE_KEYS]
    if vehiculos:
        patente = verificador._leer_patente(img, solo_recorte=True, atribuir_dos=len(vehiculos) > 1)
        if patente:
            for problema in vehiculos:
                problema['patente'] = patente
    if fuentes_para_herraje:
        elementos = salida['elementos_detectados']
        actuales = {e['key'] for e in elementos}
        locales = {p['key'] for p in local.get('predichas') or []}
        apoyo = perfil.verificadores[2]
        nuevos = prueba_completo.corroborar_cuerpo_humedos(apoyo, img, actuales, locales)
        if nuevos != actuales:
            lateral = 'contenedor_humedos_lateral'
            salida['elementos_detectados'] = [e for e in elementos if e['key'] in nuevos]
            salida['elementos_detectados'].append({'key': lateral, 'nombre': nombre_de(lateral),
                                                    'fuentes': [*fuentes_para_herraje, apoyo], 'gravedad': None})
            salida['posibles'] = [e for e in salida['posibles'] if e['key'] != lateral]
            salida['en_duda'] = [k for k in salida['en_duda'] if k != lateral]
    salida.update(verificador.costo_total(con_estado=True, con_traza=True))
    salida.update(verificador.tokens_total(desglose=True))
    return modos.completar(salida)


def _pedidos_prueba(salida, pedidos):
    salida['categorias_contexto'] = [
        {'key': clave, 'nombre': nombre_de(clave), 'fuentes': 1, 'respaldo_visual': respaldo}
        for clave, respaldo in pedidos.items()
    ]
    respaldos = {c['respaldo_visual'] for c in salida['categorias_contexto']}
    if 'compatible' in respaldos:
        salida['foto_valida'], salida['foto_valida_estado'] = True, 'corresponde'
    elif respaldos == {'contradice'}:
        salida['foto_valida'], salida['foto_valida_estado'] = False, 'no_corresponde'
        salida['descartados_por_foto'] = [dict(p, motivo_descarte='la foto no corresponde a lo que se pidió')
                                         for p in salida['problemas']]
        salida['problemas'] = []
        salida['descripcion'] = None
    else:
        salida['foto_valida_estado'] = 'sin_opinion'


def procesar(datos, contexto, verificar):
    """Pipeline completo y sincrónico. Corre fuera del event loop."""
    verificador.costo_reset()
    verificador.tokens_reset()
    img = _abrir_imagen(datos)
    local = clasificar_local(img)
    activar = (verificador.disponible() if verificar == "auto"
               else verificar not in ("0", "false", "no"))
    sin_cuota = activar and verificador.disponible() and not _hay_cuota()
    if sin_cuota:
        activar = False

    perfil = modos.perfil_actual()
    if perfil and perfil.modo == 'prueba':
        return _procesar_prueba(img, local, perfil, activar and verificador.disponible(), contexto)

    if activar and verificador.disponible():
        veri = verificador.verificar(img, CATEGORIAS, local, contexto)
        perfil = modos.perfil_actual()
        if perfil.especialista if perfil else CONTENEDORES_ESPECIALISTA:
            veri = dict(veri, inventario_contenedores=verificador.verificar_contenedores(datos))
        categorias = veri["confirmadas"]
        en_duda = veri["en_duda"]
        ctx_cats = veri["categorias_contexto"]
        descripcion = veri["descripcion"]
        # None = no se pudo juzgar (sin contexto, o los modelos no coincidieron)
        foto_valida = veri.get("foto_valida")
        posibles = veri.get("posibles") or []
        # Si el estado no vino (respuesta vieja o incompleta), se deduce del
        # booleano en vez de asumir "sin_contexto": eso daría un par imposible
        # como foto_valida=True con estado "sin_contexto".
        foto_estado = veri.get("foto_valida_estado") or (
            "corresponde" if foto_valida is True else
            "no_corresponde" if foto_valida is False else "sin_contexto")
    else:
        if sin_cuota:
            motivo = MOTIVO_CUOTA
        elif not verificador.disponible():
            motivo = "falta OPENROUTER_API_KEY"
        else:
            motivo = "desactivada por parámetro"
        veri = {"activa": False, "motivo": motivo}
        categorias = [{"key": p["key"], "nombre": p["nombre"],
                       "gravedad": (local["gravedad"] or {}).get("value"),
                       "fuentes": ["modelo_local"]}
                      for p in local["predichas"] if p["key"] != "sin_problema"]
        en_duda, ctx_cats, descripcion, foto_valida = [], [], None, None
        posibles = []
        # Sin verificación no se evaluó la foto: decirlo, para que nadie
        # interprete el null como "la foto sirve".
        foto_estado = "no_evaluado"

    # El veredicto primero; todo lo interno queda en "detalle".
    problemas = [c for c in categorias if c["key"] not in verificador.PRESENCIA]
    # fuentes se guarda en el objeto interno para que _publica pueda filtrar
    # lo solo-local; el serializador lo saca antes de publicar.
    elementos = [{"key": c["key"], "nombre": c["nombre"],
                  "fuentes": c.get("fuentes") or []}
                 for c in categorias if c["key"] in verificador.PRESENCIA]

    # Si la foto NO corresponde a lo que el vecino contó, no se puede reportar
    # lo que se vea en ella: sería abrir un reclamo por algo que el vecino no
    # pidió, mirando una foto que ya dijimos que no sirve. Los hallazgos no se
    # tiran (quedan en descartados, con el motivo), pero no son el veredicto.
    # POSIBLES: todo lo que PODRÍA ser un reporte pero no está confirmado. Se
    # devuelve siempre, incluso cuando no hay nada definitivo: es justamente
    # ahí donde le sirve a quien consume la API, para repreguntarle al vecino
    # en vez de recibir una respuesta vacía. Cada uno dice de dónde salió.
    for p in posibles:
        p.setdefault("origen", "foto")
    vistos_pos = {p["key"] for p in posibles}
    # lo que el contexto sugiere y la foto no confirmó también es un posible
    for c in ctx_cats:
        if c.get("key") and c["key"] not in vistos_pos:
            vistos_pos.add(c["key"])
            posibles.append({
                "key": c["key"], "nombre": c["nombre"],
                "gravedad": None, "fuentes": ["contexto_vecinal"],
                "origen": "contexto_vecinal",
                "respaldo_visual": c.get("respaldo_visual"),
            })

    # FUSIÓN ESCOMBROS: si el modelo local está prácticamente seguro
    # (>= FUSION_ESCOMBROS_UMBRAL) de que hay escombros y algún verificador
    # vio la misma pila de bolsas (recoleccion confirmada), el material lo
    # decide el especialista. Dos situaciones:
    # (a) escombros NO estaba confirmado: entra a problemas con las fuentes
    #     de esa pila más el local, marcado con reclasificado_por.
    # (b) escombros YA estaba confirmado (p. ej. vía la segunda mirada): no
    #     se agrega nada, pero la demotion de abajo aplica igual. Antes este
    #     caso se salteaba entero y la misma pila salía DOBLE (recoleccion +
    #     escombros), con una descripción que podía seguir negando escombros.
    # Con escombros alto y recolección baja, la pila se reclasifica. Los pesos
    # revisados permiten además el caso mixto, conservando recolección. Siempre
    # hace falta una pila corroborada por los verificadores y cumplir los vetos.
    if FUSION_ESCOMBROS and activar:
        prob_local = {p["key"]: p["score"]
                      for p in local.get("probabilidades") or []}
        esc_local = prob_local.get("retiro_escombros", 0.0)
        rec = next((c for c in problemas if c["key"] == "recoleccion"), None)
        # CORROBORACIÓN DE PILA: la fusión exige que los VLM confirmen que hay
        # una PILA real en la escena (no una foto cualquiera). Antes solo valía
        # recoleccion, pero una pila que los VLM leen como VOLUMINOSOS
        # (retiro_muebles) también es una pila real: V154 daba escombros_local
        # 1.000 / reco 0.001, pero los VLM la clasificaron como muebles, así que
        # la fusión NO inyectaba escombros por una tecnicalidad. La confianza del
        # modelo local (+ el guardia de ambivalencia reco<=0.1/0.2) sigue siendo
        # el filtro; la pila (recoleccion O muebles) es solo la corroboración.
        pila = rec or next(
            (c for c in problemas if c["key"] == "retiro_muebles"), None)
        ya_esta = any(c["key"] == "retiro_escombros" for c in problemas)
        # LA FIRMA DEL RESCATE NOCTURNO ES "escombros Y NO recoleccion". El
        # score de escombros solo NO alcanza para inyectar: medido sobre la
        # ronda de agosto, los dos falsos positivos revisados a mano (bolsas
        # blandas de día, cajas junto a un cesto) daban escombros 1.000 y
        # 0.999 CON recoleccion 0.640 y 0.982; los verdaderos (revisados o
        # de la ronda 1 nocturna) dan recoleccion 0.000-0.164. Un umbral de
        # escombros no los separa (los FP puntúan MÁS que los TP); la
        # ambivalencia del propio modelo local sí, 5/5 en los casos
        # revisados con los pesos anteriores. La ruta mixta de abajo exige los
        # nuevos cabezales, que también se validaron contra esos negativos.
        # Si una pasada dirigida ya adjudicó los escombros (por ejemplo la
        # validación cruzada: los otros modelos miraron ESE objeto y dijeron
        # que no está), la fusión NO los vuelve a inyectar por la ventana
        # marcados como "reclasificado_por: modelo_local" (hallazgo de codex).
        _esc_adjudicado = "retiro_escombros" in set(
            veri.get("adjudicadas_dirigidas") or [])
        # GUARDA PODA: si los verificadores confirmaron retiro_poda, la pila es
        # materia vegetal (ramas, fardos, bolsas de poda), no escombros. El
        # modelo local a veces puntúa escombros 1.000 sobre una pila de poda con
        # bolsas negras (M020: poda confirmada por los 3 VLM, local escombros
        # 1.000/recoleccion 0.000 -> la fusión inyectaba escombros). La poda y
        # los escombros son flujos distintos: con poda confirmada no se inyecta.
        _poda_confirmada = any(c["key"] == "retiro_poda" for c in problemas)
        _reco_local = prob_local.get("recoleccion", 1.0)
        # nivel confiado (>=0.95, reco<=0.2) O nivel de rescate (>=0.70,
        # reco<=0.1, más estricto): ver la nota de los umbrales arriba.
        _esc_confiado = (esc_local >= FUSION_ESCOMBROS_UMBRAL
                         and _reco_local <= FUSION_ESCOMBROS_RECO_BAJA)
        _esc_rescate = (esc_local >= FUSION_ESCOMBROS_UMBRAL_RESCATE
                        and _reco_local <= FUSION_ESCOMBROS_RECO_RESCATE)
        # El rechazo dirigido de los VLM (_esc_adjudicado) veta la inyección,
        # SALVO el caso ACOTADO de V154: nivel CONFIADO (>=0.95) con una pila que
        # los VLM sólo vieron como MUEBLES (rec is None, ni siquiera la llamaron
        # recoleccion). Ahí su "no" dirigido no es informativo: no ven escombros
        # embolsados (techo probado) y ni reconocieron una pila de bolsas. Con
        # recoleccion CONFIRMADA el rechazo dirigido SÍ se respeta (protege el FP
        # tipo bolsas-blandas/comida donde el "no" dirigido sí vale). La poda
        # veta AMBOS niveles siempre (M020).
        _veto_dirigido = _esc_adjudicado and not (_esc_confiado and rec is None)
        # Los cabezales revisados separan las bolsas domésticas de los restos
        # de obra también cuando hay cartón independiente. Los pesos anteriores
        # no habilitan esta ruta: sus falsos positivos motivaron el veto mixto.
        _esc_mixto = (local.get("revision_material") == "escombros-preservacion-20260906"
                      and (local.get("escombros_mixtos") or 0) >= .95
                      and esc_local >= FUSION_ESCOMBROS_UMBRAL
                      and _reco_local >= .95 and rec is not None)
        _dispara_fusion = ((_esc_confiado or _esc_rescate or _esc_mixto)
                           and pila is not None and not _poda_confirmada
                           and not _veto_dirigido)
        if _dispara_fusion:
            agrego_escombros = False
            if not ya_esta:
                fuentes_esc = ["modelo_local"] + [
                    f for f in (pila.get("fuentes") or []) if f != "modelo_local"]
                problemas.append({
                    "key": "retiro_escombros",
                    "nombre": CATEGORIAS.get("retiro_escombros", {}).get(
                        "nombre", "retiro_escombros"),
                    "gravedad": pila.get("gravedad"),
                    "fuentes": fuentes_esc,
                    "reclasificado_por": "modelo_local",
                })
                agrego_escombros = True
            solo_escombros = (prob_local.get("recoleccion", 1.0)
                              <= FUSION_ESCOMBROS_RECO_BAJA)
            if solo_escombros and rec is not None:
                problemas = [c for c in problemas if c["key"] != "recoleccion"]
                if "recoleccion" not in vistos_pos:
                    vistos_pos.add("recoleccion")
                    posibles.append(dict(
                        rec, origen="foto",
                        motivo="la pila de bolsas fue reclasificada como "
                               "escombros; basura común casi no se detecta"))
            # La descripción la redactó el árbitro con lo que vieron los
            # verificadores ("bolsas de residuos"); sin esta nota quedaría
            # contradiciendo al veredicto reclasificado. Y si el árbitro
            # negó escombros ("no se identifican escombros"), esa frase
            # quedó obsoleta: se quita antes de agregar la nota. En
            # castellano de vecino, sin claves internas. Solo se toca la
            # descripción cuando la fusión cambió el veredicto (agregó
            # escombros o bajó recoleccion): con escombros ya confirmado y
            # pila mixta, la descripción vigente ya cuenta las dos cosas.
            # solo se reescribe la descripción cuando la fusión CAMBIÓ algo:
            # agregó escombros, o demotó recoleccion de verdad (rec presente).
            # Con muebles-only y escombros ya confirmado no cambia nada y la
            # nota "las bolsas" sería falsa (hallazgo de codex).
            if agrego_escombros or (solo_escombros and rec is not None):
                if descripcion:
                    # También "cascote" y "material de obra": el árbitro niega
                    # escombros con esas palabras ("no hay evidencia clara de
                    # cascote") y la frase quedaría contradiciendo la nota.
                    _niega = re.compile(r"escombro|cascote|material(?:es)? de obra",
                                        re.IGNORECASE)
                    frases = [f for f in re.split(r"(?<=[.!?])\s+", descripcion)
                              if f and not _niega.search(f)]
                    descripcion = " ".join(frases)
                # La nota NO afirma lo que nadie puede ver en la foto: dice
                # que las bolsas PARECEN de obra y que hay que confirmarlo.
                # El caso que lo obligó (U035) es una pila chica y lejana al
                # atardecer donde el texto anterior ("el análisis del material
                # indica que las bolsas contienen escombros de obra") sonaba a
                # peritaje y no se sostenía mirando la foto.
                nota = ("Por su forma y su porte, las bolsas parecen contener "
                        "escombros de obra y no basura domiciliaria común; "
                        "conviene confirmarlo en el lugar." if solo_escombros
                        else "Entre las bolsas parece haber también escombros "
                        "de obra; conviene confirmarlo en el lugar.")
                descripcion = (descripcion.rstrip() + " " + nota
                               if descripcion else nota)

    # MISMAS BOLSAS, DOS CATEGORÍAS: con escombros confirmado por los
    # verificadores, una recoleccion sostenida por UN solo modelo de visión
    # cuya evidencia solo nombra bolsas o sacos (ningún otro residuo) es casi
    # siempre la MISMA pila leída dos veces: el modelo que la ve como basura
    # no sabe que son escombros, así que la instrucción de la rúbrica de no
    # duplicar no lo alcanza. Caso real: dos sacos densos con polvo,
    # escombros confirmado por dos verificadores, y el tercero votando "dos
    # bolsas de residuos" sobre los mismos bultos. Con DOS modelos viendo
    # basura común, o con la evidencia nombrando otra cosa además de las
    # bolsas (cajas, cartones, restos sueltos, comida), no se toca nada: las
    # escenas mixtas son legítimas y protegidas.
    rec_dup = next((c for c in problemas if c["key"] == "recoleccion"), None)
    if rec_dup is not None and any(c["key"] == "retiro_escombros"
                                   for c in problemas):
        vlm_rec = [f for f in (rec_dup.get("fuentes") or [])
                   if f != "modelo_local"]
        # Confirmar que existe un saco no confirma basura domiciliaria. Si el
        # mismo revisor lo clasificó como obra y la repregunta vuelve a nombrar
        # cemento/escombros, ese voto no demuestra una segunda pila común.
        for v in veri.get("verificadores") or []:
            keys_v = {c.get("key") for c in v.get("categorias") or []}
            if "retiro_escombros" not in keys_v or "recoleccion" in keys_v:
                continue
            for q in veri.get("repreguntas") or []:
                if q.get("key") != "recoleccion":
                    continue
                for respuesta in q.get("respuestas") or []:
                    material = verificador._sin_negado(respuesta.get("que_es") or "")
                    if (respuesta.get("modelo") == v.get("modelo")
                            and respuesta.get("veredicto") == "presente"
                            and re.search(r"\bescombro\w*\b|\bcemento\b|material de obra", material)):
                        vlm_rec = [f for f in vlm_rec if f != v.get("modelo")]
        evid_rec = ""
        for v in (veri.get("verificadores") or []):
            if vlm_rec and v.get("modelo") == vlm_rec[0]:
                for c in v.get("categorias") or []:
                    if c.get("key") == "recoleccion":
                        evid_rec = verificador._norm_texto(
                            c.get("evidencia") or "")
        solo_bolsas = bool(
            len(vlm_rec) == 1
            and re.search(r"\bbolsas?\b|\bsacos?\b", evid_rec)
            and not re.search(r"caja|carton|papel|envoltorio|suelt|desparram|"
                              r"restos|comida|panal|organic|mezcla|botella|"
                              r"envase|lata\b|latas\b", evid_rec))
        if solo_bolsas:
            problemas = [c for c in problemas if c["key"] != "recoleccion"]
            if "recoleccion" not in vistos_pos:
                vistos_pos.add("recoleccion")
                posibles.append(dict(
                    rec_dup, origen="foto",
                    motivo="las bolsas descritas parecen ser los mismos sacos "
                           "ya reportados como escombros"))

    descartados = []
    if foto_valida is False:
        # La foto no muestra lo que el vecino reclamó: lo que vieron los
        # modelos es OTRA cosa, no lo que él vino a reportar. Se guarda pero
        # no se reporta, y el reclamo se arma con lo que dijo el vecino.
        if problemas:
            descartados = [dict(c, motivo_descarte="la foto no corresponde a lo "
                                "que el vecino reportó") for c in problemas]
            # No se reportan, pero siguen siendo cosas que podrían ser un
            # reporte: van a posibles marcadas con su origen, para que se
            # entienda que salieron de una foto que no venía al caso.
            for c in descartados:
                if c["key"] not in vistos_pos:
                    vistos_pos.add(c["key"])
                    posibles.append(dict(c, origen="foto_no_relacionada"))
        problemas = list(veri.get("por_contexto") or [])
        if isinstance(veri, dict) and veri.get("confirmadas"):
            veri = dict(veri, confirmadas=[c for c in veri["confirmadas"]
                                           if c["key"] in verificador.PRESENCIA],
                        descartadas_por_foto=[c for c in veri["confirmadas"]
                                              if c["key"] not in verificador.PRESENCIA])

    gravedades = [c["gravedad"] for c in problemas if c.get("gravedad")]
    salida = {
        "version": VERSION_API,
        # Costo real en USD de las llamadas a OpenRouter de esta foto (0 si no
        # hubo verificación). _publica() lo deja pasar como campo aditivo.
        "costo_api": 0,
        # Sobre el objeto INTERNO. _publica() recalcula los dos sobre lo que
        # queda visible después de filtrar lo solo-local, y ahí valen las
        # invariantes del contrato: hay_problema == bool(problemas) y
        # hay_reclamo == bool(problemas or categorias_contexto).
        "hay_problema": bool(problemas),
        "hay_reclamo": bool(problemas) or bool(ctx_cats),
        "gravedad_maxima": max(gravedades) if gravedades else None,
        "problemas": problemas,
        "descripcion": descripcion,
        "categorias_contexto": ctx_cats,
        "foto_valida": foto_valida,
        "foto_valida_estado": foto_estado,
        "descartados_por_foto": descartados,
        # Lo que vio UNA sola fuente. No es un problema confirmado: se ofrece
        # para que el consumidor repregunte, no para reportarlo como un hecho.
        "posibles": posibles,
        "elementos_detectados": elementos,
        "en_duda": en_duda,
        # Legibilidad de la foto. Es informativa: no filtra ni degrada nada
        # (ver verificador.calidad_foto, donde está la medición que descarta
        # usarla como compuerta). Sirve para triar un lote y para revisar el
        # criterio cuando haya etiquetas nuevas. Va envuelta porque una foto
        # rara no puede tumbar el análisis entero (hallazgo de codex).
        "calidad_foto": _calidad_segura(img),
        "detalle": {"modelo_local": local, "verificacion": veri},
    }
    # Patente leída de la chapa del vehículo reportado (dos lectores
    # coincidentes; ver README). Campo aditivo: ausente cuando no la hay.
    if veri.get("patente"):
        salida["patente"] = veri["patente"]
    if politica_escombros.requiere_revision(salida, contexto):
        perfil = modos.perfil_actual()
        if perfil and perfil.modo != "alto" and len(set(perfil.verificadores)) < 2:
            modos.omitir("alcance_escombros", ("retiro_escombros", "recoleccion"))
        else:
            revision = verificador.validar_alcance_escombros(img, contexto)

            def leer_carga():
                lector = perfil.verificadores[0]
                evidencia = prueba_completo._carga_de_obra(lector, prueba_completo._vistas(img))
                return (lector, evidencia) if evidencia else None

            salida = politica_escombros.aplicar(
                salida, revision, CATEGORIAS,
                leer_carga if perfil and perfil.modo == "alto" and not contexto else None)
    if politica_escombros.requiere_obra_servicios(salida):
        revision_obra = verificador.validar_contexto_obra_servicios(contexto)
        salida = politica_escombros.aplicar_obra_servicios(salida, revision_obra)
    perfil = modos.perfil_actual()
    if perfil and perfil.modo == "alto" and veri.get("activa") is True:
        salida = revision_omisiones.revisar(img, salida, CATEGORIAS, contexto=contexto)
        salida = revision_cordon.revisar(img, salida)
        salida = revision_vereda.revisar(img, salida)
        salida = revision_fragmentos.revisar(img, salida)
        salida = revision_ramas.revisar(img, salida, perfil, contexto)
        veri_actual = dict((salida.get("detalle") or {}).get("verificacion") or {})
        lecturas = veri_actual.get("verificadores") or []
        previa = evaluacion_foto.aplicar({"problemas": list(salida.get("problemas") or [])}, lecturas)
        previa['revision_cordon'] = veri_actual.get('revision_cordon')
        if verificador.MODELO_PRIORIDAD_COMPARACION and prioridad.requiere_comparacion(previa, lecturas):
            try:
                candidatos = prioridad.armar_candidatos(previa, lecturas, CATEGORIAS)
                veri_actual["prioridad_comparacion"] = verificador.comparar_prioridad(
                    img, candidatos)
            except Exception:
                veri_actual["prioridad_comparacion_error"] = True
            detalle = dict(salida.get("detalle") or {})
            detalle["verificacion"] = veri_actual
            salida["detalle"] = detalle
    salida["costo_api"] = verificador.costo_total()
    salida.update(verificador.tokens_total(desglose=True))
    return modos.completar(salida)


def _terminos_prohibidos():
    """Nombres internos que un texto público jamás debe contener."""
    modelos = [m for m in (list(verificador.VERIFICADORES) + [verificador.ARBITRO]) if m]
    modelos += [m for p in PERFILES.values() for m in (*p.verificadores, p.arbitro) if m]
    modelos += [m for variable in modos.CONFIG_MODELOS_ALTO for m in modos.leer_modelos(variable)]
    modelos += list(patentes.LECTORES)
    partes = [re.escape(m) for m in modelos]
    # también el nombre pelado, sin el proveedor: "gpt-5-mini" a secas
    partes += [re.escape(m.split("/", 1)[1]) for m in modelos if "/" in m]
    # Solo frases atadas al MECANISMO de clasificación. Genéricos como
    # "sistema interno" o "fuente local" describen cosas reales de la vía
    # pública (el sistema interno de un semáforo, una fuente) y borrarían
    # descripciones válidas.
    partes += [r"modelo[_ ]local", r"\bscore\b", r"probabilidad(?:es)?\s+local(?:es)?",
               r"clasificador\s+(?:local|propio|interno)", r"modelo\s+interno"]
    return re.compile("|".join(partes), re.IGNORECASE)


_MOTIVO_GENERICO = ("Sin evidencia visual suficiente: ningún análisis de la foto "
                    "describe esta categoría con un objeto concreto.")


def _sanear_motivo(texto):
    """Backstop del prompt: si el motivo del árbitro nombra el mecanismo
    interno (modelos, scores, "modelo local"), se reemplaza entero por uno
    genérico en vez de operarlo palabra por palabra."""
    if not texto:
        return texto
    return _MOTIVO_GENERICO if _terminos_prohibidos().search(texto) else texto


def _publica(r, contexto=""):
    """Veredicto y diagnóstico local separado de las incidencias confirmadas."""
    veri = (r.get("detalle") or {}).get("verificacion") or {}
    pub = {k: v for k, v in r.items() if k != "detalle"}

    def _visible(c):
        # Una entrada sostenida SOLO por el modelo local no se publica.
        fuentes = c.get("fuentes") or []
        return bool(set(fuentes) - {"modelo_local"})

    def _entrada(c, patente_ok=False):
        e = {k: v for k, v in c.items() if k != "fuentes"}
        # "fuentes" público es un CONTEO (cuántas fuentes del consenso la
        # sostienen), nunca la lista de nombres.
        e["fuentes"] = len(c.get("fuentes") or [])
        if "motivo" in e:
            e["motivo"] = _sanear_motivo(e["motivo"])
        # La patente publicada vive SOLO en problemas confirmados: un
        # hallazgo que cayó a posibles o a descartados_por_foto no la
        # arrastra (README, contrato de `patente`). "parte" (cesto/contenedor
        # dañado: cuerpo/tapa/pedal) sigue el mismo contrato.
        if not patente_ok:
            e.pop("patente", None)
            e.pop("parte", None)
            # Los campos de detalle (#202 bolsas, #201 objeto, #203 objetos)
            # siguen el mismo contrato.
            for campo in verificador.campos_detalle(c.get("key")):
                e.pop(campo, None)
        return e

    for campo in ("problemas", "posibles", "descartados_por_foto"):
        pub[campo] = [_entrada(c, patente_ok=(campo == "problemas"))
                      for c in (r.get(campo) or []) if _visible(c)]
    # En un problema confirmado el campo de detalle está SIEMPRE: null cuando
    # ninguna lectura lo trajo (por ejemplo escombros inyectados por la fusión
    # del modelo local, que no cuenta bolsas).
    for c in pub["problemas"]:
        for campo, defecto in verificador.campos_detalle(c.get("key")).items():
            c.setdefault(campo, defecto)

    # elementos_detectados y en_duda también pueden nacer solo del modelo
    # local (modo sin verificación; árbitro caído): mismo filtro. en_duda es
    # una lista de claves peladas, así que las fuentes se buscan en el objeto
    # interno; una clave que no se puede rastrear no se publica.
    pub["elementos_detectados"] = [
        {"key": c.get("key"), "nombre": c.get("nombre")}
        for c in (r.get("elementos_detectados") or []) if _visible(c)]
    # Primero el mapa directo del verificador (cubre las claves de PRESENCIA,
    # que no viajan en posibles); posibles/problemas quedan de respaldo.
    _fuentes_de = {p.get("key"): p.get("fuentes") or []
                   for p in (r.get("posibles") or []) + (r.get("problemas") or [])}
    _fuentes_de.update(veri.get("fuentes_en_duda") or {})
    pub["en_duda"] = [k for k in (r.get("en_duda") or [])
                      if set(_fuentes_de.get(k, [])) - {"modelo_local"}]

    # La descripción consolidada la redacta un LLM: mismo backstop que los
    # motivos para que no cuente el mecanismo interno.
    pub["descripcion"] = _sanear_motivo(pub.get("descripcion"))
    keys_publicas = {c.get("key") for c in pub["problemas"]}
    if pub.get("descripcion"):
        pub["descripcion"] = " ".join(
            f for f in re.split(r"(?<=[.!?])\s+", pub["descripcion"])
            if not (verificador._trabajos_contenedor_descritos(f) - keys_publicas))
    if any(c.get("key") == "retiro_escombros" for c in pub["problemas"]):
        frases = re.split(r"(?<=[.!?])\s+", pub.get("descripcion") or "")
        limpias = [f for f in frases if not verificador._niega_escombros(f)]
        if len(limpias) != len(frases):
            pub["descripcion"] = " ".join(limpias + [
                "Se detectan escombros o restos de obra para retirar."]).strip()

    # Confianza por problema, derivada del CONTEO de fuentes (determinística,
    # nada de porcentajes auto-reportados por los modelos): 3+ fuentes alta,
    # 2 media. La excepción contextual de escombros usa una fuente humana
    # y confianza baja, sin contar la revisión de alcance como voto material.
    for c in pub["problemas"]:
        c["confianza"] = ("baja" if pub.get("modo") == "prueba" or (
                              c.get("origen") == "contexto_vecinal" and c["fuentes"] == 1) else
                          "alta" if c["fuentes"] >= 3 else "media")

    # Las invariantes del contrato valen sobre lo PUBLICADO: si el filtro
    # sacó el único problema (modo sin verificación), hay_problema es false.
    gravedades = [c["gravedad"] for c in pub["problemas"] if c.get("gravedad")]
    pub["hay_problema"] = bool(pub["problemas"])
    pub["hay_reclamo"] = bool(pub["problemas"]) or bool(pub.get("categorias_contexto"))
    pub["gravedad_maxima"] = max(gravedades) if gravedades else None

    # Predominante: la categoría que domina la escena, para que el cliente
    # pueda reportar "lo principal" sin reglas propias. Mayor gravedad gana;
    # a igual gravedad desempatan las fuentes. Solo entre problemas
    # confirmados; con un solo problema es ese.
    if pub["problemas"]:
        dom = max(pub["problemas"],
                  key=lambda c: (c.get("gravedad") or 0, c.get("fuentes") or 0))
        pub["predominante"] = dom.get("key") or dom.get("codigo")
    else:
        pub["predominante"] = None

    pub["verificacion_activa"] = bool(veri.get("activa"))
    if not veri.get("activa") and veri.get("motivo"):
        pub["verificacion_motivo"] = veri["motivo"]
    pub["modelos"] = [
        {"modelo": v.get("modelo"), "ok": v.get("ok"),
         "sin_problema": v.get("sin_problema"),
         "foto_corresponde": v.get("foto_corresponde"),
         # anulada_por: el voto existió pero una pasada dirigida lo retiró
         # del consenso (p. ej. la base del contenedor leída como chatarra).
         # Se publica anotado: el veredicto crudo del modelo no se falsifica.
         "categorias": [{"key": c.get("key"), "gravedad": c.get("gravedad"),
                         "evidencia": c.get("evidencia"),
                         **({"mercaderia_visible": c["mercaderia_visible"]}
                            if c.get("mercaderia_visible") else {}),
                         **({"anulada_por": c["anulada_por"]}
                            if c.get("anulada_por") else {})}
                        for c in (v.get("categorias") or [])],
         "descripcion": v.get("descripcion"),
         # Lectura de ámbito, calidad y encuadre de cada lector (#97, #102), para
         # auditar la mayoría publicada en evaluacion_foto y contexto_visual.
         # Ya está normalizada. Normalizarla otra vez borraba el ámbito porque
         # la primera normalización no conserva evidencia_ambito.
         "evaluacion_foto": ({k: valor for k, valor in v['evaluacion_foto'].items()
                              if k in {'ambito', 'calidad_suficiente', 'motivos_calidad',
                                       'contexto_suficiente', 'motivos_contexto'}}
                             if isinstance(v.get('evaluacion_foto'), dict) else None),
         **{k: v[k] for k in ('encuadre_higiene', 'aptitud_higiene', 'evaluacion_foto_inicial') if k in v}}
        for v in (veri.get("verificadores") or [])]
    local = (r.get("detalle") or {}).get("modelo_local") or {}
    if local.get("probabilidades"):
        pub["modelo_local"] = {
            "probabilidades": [{"key": p.get("key"), "nombre": p.get("nombre"),
                                 "score": p.get("score")}
                                for p in local["probabilidades"]],
            "umbral": local.get("umbral"),
            "revision_material": local.get("revision_material"),
        }
        for campo in ("revision_contenedores", "escombros_mixtos"):
            if local.get(campo) is not None:
                pub["modelo_local"][campo] = local[campo]
    if veri.get("inventario_contenedores") is not None:
        pub = especialista_contenedores.aplicar(pub, veri["inventario_contenedores"], CATEGORIAS)
    if veri.get('revision_omisiones') is not None:
        pub['revision_omisiones'] = veri['revision_omisiones']
    if veri.get('revision_vereda') is not None:
        pub['revision_vereda'] = veri['revision_vereda']
    if veri.get('revision_fragmentos') is not None:
        pub['revision_fragmentos'] = veri['revision_fragmentos']
    if veri.get('revision_cordon') is not None:
        pub['revision_cordon'] = veri['revision_cordon']
    if isinstance(pub.get("verificacion_escombros"), dict):
        pub["verificacion_escombros"] = dict(pub["verificacion_escombros"], **revision_publica.publicar(
            veri.get("alcance_escombros"), veri.get("decision_alcance"),
            sanear=_sanear_motivo, limite=verificador.EVID_MAX))
    pub = evaluacion_foto.aplicar(pub, veri.get('verificadores') or [])
    pub['observaciones_higiene'] = observaciones_higiene.publicar(veri.get('verificadores') or [],
        veri.get('alcance_escombros'), pub['evaluacion_foto']['rechazada'], pub.get('problemas') or [])
    observaciones_higiene.ajustar_presentacion(pub)
    pub['problema_principal'] = prioridad.seleccionar(
        pub, veri.get('verificadores') or [],
        comparacion=prioridad.desde_guardada(veri))
    pub['solicitudes_sugeridas'] = prioridad.proponer_solicitudes(pub)
    auditorias = list(veri.get('repreguntas') or [])
    if veri.get('escombros_excluidos_por_material') is True:
        auditorias.append({'key': 'retiro_escombros', 'descarte_independiente': True, 'confirmo': False})
    prioridad.ajustar_descripcion(pub, veri.get('verificadores') or [], auditorias)
    sin_descarte = {q.get('key') for q in auditorias
                   if q.get('descarte_independiente') is True and not q.get('confirmo')}
    for c in pub.get('posibles') or []:
        if c.get('key') in sin_descarte:
            c['motivo'] = ('No se corroboró un objeto voluminoso descartado aparte de la persona '
                           'y sus pertenencias.' if c['key'] == 'retiro_muebles' else
                           'No se corroboraron residuos descartados aparte de la persona '
                           'y sus pertenencias.')
            c['verificacion_descarte_independiente'] = 'sin_corroborar'
    pub['hay_problema'] = bool(pub.get('problemas'))
    pub['hay_reclamo'] = bool(pub.get('problemas')) or bool(pub.get('categorias_contexto'))
    pub['conclusion'] = _conclusion(pub)
    if pub['conclusion']['estado'] == 'preliminar':
        pub['descripcion'] = pub['conclusion']['texto']
    contexto_ocupacion.aplicar(pub, contexto, respaldo_previo=any(
        v.get("respaldo_previo_ocupacion") for v in (veri.get("verificadores") or [])))
    return pub


def _conclusion(pub):
    """Conclusión legible sobre lo PUBLICADO (#122).

    No cambia problemas ni las invariantes: en un modo sin árbitro (Económico),
    los posibles de la foto que nadie arbitró se presentan como lectura
    preliminar que requiere corroboración, en vez de "sin problemas".
    """
    if (pub.get('evaluacion_foto') or {}).get('rechazada'):
        return {'estado': 'rechazada', 'categorias': [], 'requiere_revision': False,
                'texto': (pub.get('evaluacion_foto') or {}).get('indicacion')}
    if pub.get('problemas'):
        cats = [{'key': c.get('key'), 'nombre': c.get('nombre')} for c in pub['problemas']]
        return {'estado': 'confirmada', 'categorias': cats, 'requiere_revision': False,
                'texto': 'Incidencias confirmadas: ' + ', '.join(c['nombre'] or c['key'] or '' for c in cats) + '.'}
    if pub.get('categorias_contexto'):
        cats = [{'key': c.get('key'), 'nombre': c.get('nombre')} for c in pub['categorias_contexto']]
        return {'estado': 'por_texto', 'categorias': cats, 'requiere_revision': False,
                'texto': 'Reclamo según tu texto, sin confirmación en la foto.'}
    perfil = PERFILES.get(pub.get('modo')) if hasattr(PERFILES, 'get') else None
    # Solo Económico: un Completo o Equilibrado sin árbitro configurado es una
    # degradación, no un modo de lectura única.
    sin_arbitro = pub.get('modo') in {'bajo', 'prueba'} and perfil is not None and not perfil.arbitro
    preliminares = [c for c in pub.get('posibles') or []
                    if isinstance(c, dict) and c.get('key') and c.get('origen') == 'foto'
                    and not c.get('arbitro')] if sin_arbitro else []
    if preliminares:
        cats = [{'key': c['key'], 'nombre': c.get('nombre') or nombre_de(c['key'])} for c in preliminares]
        # Los nombres del catálogo empiezan en mayúscula; dentro de la frase van en minúscula
        # (salvo siglas o nombres propios, que no tenemos en el catálogo).
        nombres = [c['nombre'][0].lower() + c['nombre'][1:] if c['nombre'] else c['key'] for c in cats]
        lista = nombres[0] if len(nombres) == 1 else ', '.join(nombres[:-1]) + ' y ' + nombres[-1]
        return {'estado': 'preliminar', 'categorias': cats, 'requiere_revision': True,
                'texto': 'Lectura preliminar: se detectaron indicios de ' + lista + '. Requieren corroboración.'}
    return {'estado': 'sin_indicios', 'categorias': [], 'requiere_revision': False,
            'texto': 'No se confirmaron problemas con la evidencia disponible.'}


app = FastAPI(title="Ojo Urbano")


@app.middleware("http")
async def guardias(request, call_next):
    """Token, tamaño declarado y límite por IP ANTES de parsear el multipart.

    La ruta se saca de scope["path"], que es la MISMA que usa el router. Con
    request.url.path no alcanza: se arma con el header Host, así que un
    "Host: evil?" deja el path en "" y el pedido esquiva todas las guardas
    mientras el router igual despacha /clasificar.
    """
    ruta = request.scope.get("path", "").rstrip("/")
    es_lote = ruta.endswith("/vehiculo/lote") or ruta.endswith("/vehiculo/sello")
    es_comparar = ruta.endswith("/comparar") or ruta.endswith("/vehiculo") or es_lote
    if request.method == "POST" and (ruta.endswith("/clasificar")
                                     or ruta.endswith("/trabajos") or es_comparar):
        # En bytes: compare_digest sobre str falla con un token no ASCII.
        if API_TOKEN and not hmac.compare_digest(
                request.headers.get("x-api-token", "").encode("utf-8", "surrogateescape"),
                API_TOKEN.encode("utf-8")):
            return JSONResponse({"detail": "token inválido o ausente"}, status_code=401)
        declarado = request.headers.get("content-length", "")
        # Con Transfer-Encoding el cuerpo real no es el que declara
        # Content-Length, y el techo de abajo mediría el número equivocado.
        if not declarado.isdigit() or "transfer-encoding" in request.headers:
            # Sin Content-Length (cuerpo chunked) el techo de tamaño no se
            # puede aplicar antes de que el parser multipart lea todo. Los
            # navegadores y curl siempre lo mandan en un multipart.
            return JSONResponse(
                {"detail": "hace falta Content-Length"}, status_code=411)
        # El Content-Length mide el multipart entero (boundaries, headers y el
        # contexto), no solo la foto: sin este margen una foto justo en el
        # límite se rechazaría por el envoltorio. El techo exacto de la foto lo
        # aplica _leer_acotado.
        # /comparar lleva DOS fotos, cada una con el mismo techo que /clasificar;
        # el techo exacto por archivo lo aplica _leer_acotado.
        fotos = 2 if es_comparar else 1
        if es_lote:
            # El intermediario web acepta 32 MB por pedido en total.
            fotos = 3
        if int(declarado) > fotos * MAX_BYTES + MARGEN_MULTIPART:
            return JSONResponse(
                {"detail": ("cada foto" if es_comparar else "la foto")
                 + f" supera el límite de {MAX_BYTES // (1024 * 1024)} MB"},
                status_code=413)
        ip = _ip_cliente(request)
        # El sello no consulta modelos: tiene su propia cuota y no gasta la de análisis.
        permitido, espera = (_permitir("sello " + ip, RATE_LIMITE * 10)
                             if ruta.endswith("/vehiculo/sello") else _permitir(ip))
        if not permitido:
            return JSONResponse(
                {"detail": "demasiados pedidos; probá de nuevo más tarde"},
                status_code=429, headers={"Retry-After": str(espera)})
    respuesta = await call_next(request)
    if request.url.path.rstrip("/") == "/salud":
        respuesta.headers["Cache-Control"] = "no-store"
    return respuesta


@app.get("/salud")
def salud():
    canonicas = sorted({verificador.FOLD_LOCAL.get(k, k) for k in clases})
    completo = PERFILES['alto']
    return {"ok": True, "clases": canonicas,
            "verificacion": bool(completo.motivo is None and completo.verificadores and verificador.api_key()),
            "verificadores": completo.verificadores,
            "arbitro": verificador.ARBITRO or None,
            "inventario_contenedores": CONTENEDORES_ESPECIALISTA,
            "modos_analisis": [p.publico() for p in PERFILES.values()]}


def _saturado():
    # Si ya hay tantos trabajos perdidos como lugar de reserva, aceptar uno
    # más lo mandaría a la cola del executor, que no tiene techo: el pedido no
    # se respondería nunca y encima seguiría pagando verificaciones. Mejor
    # decir que no.
    with _perdidos["lock"]:
        return _perdidos["vivos"] >= ABANDONO_MAX


def _503(detalle, reintento=5):
    # Retry-After para que cualquier cliente sepa cuándo vale la pena volver.
    return HTTPException(503, detalle, headers={"Retry-After": str(reintento)})


async def _esperar_cupo(huella, tipo="sync"):
    """Espera el turno FIFO por el cupo. Devuelve "cupo" (quedó tomado) o
    "cache" (un pedido idéntico terminó mientras esperábamos y el resultado
    ya está guardado). Levanta 503 si la cola está llena o se agotó la
    espera. Corre entero en el event loop: las colas no tienen lock y la
    justicia FIFO depende de que un solo hilo las toque.

    tipo="sync": carril prioritario, acotado por COLA_MAX y ESPERA_CUPO
    (la conexión abierta no aguanta más que eso). tipo="trabajo": carril de
    los trabajos asíncronos, sin techo propio acá (la admisión ya lo acotó
    con TRABAJOS_MAX) y con paciencia TRABAJO_ESPERA; solo toma el cupo
    cuando no hay ningún sincrónico formado."""
    if tipo == "sync":
        # Sin nadie esperando en el carril propio, el camino rápido de
        # siempre; los trabajos encolados no frenan a un sincrónico (esa es
        # la prioridad). Con cola propia, el nuevo se forma atrás: si pudiera
        # tomar el cupo directo se lo robaría a los que llegaron antes.
        if not _cola and _cupos.acquire(blocking=False):
            return "cupo"
        if len(_cola) >= COLA_MAX or ESPERA_CUPO <= 0:
            raise _503("el servidor está ocupado; reintentá en un momento")
        cola, espera = _cola, ESPERA_CUPO
    else:
        # Un trabajo respeta a los dos carriles: el camino rápido solo si no
        # hay NADIE esperando.
        if not _cola and not _cola_trab and _cupos.acquire(blocking=False):
            return "cupo"
        cola, espera = _cola_trab, TRABAJO_ESPERA
    token = object()
    cola.append(token)
    try:
        vence = time.monotonic() + espera
        while True:
            # Si la misma foto terminó mientras esperábamos, no hace falta
            # cupo ni volver a pagarla: el hilo ya la dejó en la caché.
            if _cache_leer(huella) is not None:
                return "cache"
            # Solo el primero de su cola puede tomar el cupo; y un trabajo,
            # solo si no hay ningún sincrónico formado.
            if cola[0] is token and (tipo == "sync" or not _cola) \
                    and _cupos.acquire(blocking=False):
                return "cupo"
            if time.monotonic() >= vence:
                raise _503("el servidor está ocupado; reintentá en un momento")
            await asyncio.sleep(0.3)
    finally:
        # Sale de la cola pase lo que pase: también si el cliente abortó y
        # la corrutina se canceló en el sleep. Un token filtrado dejaría la
        # cola llena para siempre.
        try:
            cola.remove(token)
        except ValueError:
            pass


async def _perfil_formulario(request, *, admite_prueba=False):
    if any(k == "modo" or k.startswith("modo[") for k in request.query_params):
        raise HTTPException(422, "Enviá modo como un campo del formulario, no en la consulta de la URL.")
    formulario = await request.form()
    if any(k.startswith("modo[") for k in formulario):
        raise HTTPException(422, "modo debe ser un único valor.")
    valor = formulario.get("modo", "alto")
    if not isinstance(valor, str) or valor not in modos.NOMBRES:
        raise HTTPException(422, "Elegí un modo válido. Si lo omitís se usa Completo.")
    if valor == 'prueba' and not admite_prueba:
        raise HTTPException(422, "Completo (prueba) está disponible para clasificar fotos.")
    perfil = PERFILES[valor]
    if perfil.motivo:
        raise HTTPException(503, "El modo elegido no está disponible: " + perfil.motivo + ".")
    return perfil


@app.post("/clasificar")
@app.post("/clasificar/", include_in_schema=False)
async def clasificar(request: Request, file: UploadFile = File(...),
                     verificar: str = "auto", contexto: str = Form(""),
                     modo: Any = Form("alto", description="Modo de análisis: bajo, medio, alto o prueba.")):
    perfil = await _perfil_formulario(request, admite_prueba=True)
    datos = await _leer_acotado(file)
    contexto = (contexto or "").strip()[:CONTEXTO_MAX]

    # La misma foto con el mismo contexto no se vuelve a pagar.
    huella = modos.identidad(datos, contexto, verificar, perfil)
    # La caché guarda el objeto INTERNO completo; la respuesta SIEMPRE pasa
    # por el serializador v4. No hay escotilla que devuelva los internals.
    respuesta = _cache_leer(huella)
    if respuesta is not None:
        return JSONResponse(_publica(_traza_cache(respuesta), contexto))

    # Acá hubo una deduplicación de pedidos en vuelo (que el segundo pedido
    # de la misma foto se colgara del primero en vez de pagarla dos veces).
    # Se sacó a propósito: hacía esperar a los waiters SIN TECHO, reteniendo
    # cada uno su copia de hasta MAX_BYTES (~600 MB de una sola IP con los
    # defaults). La cola de ahora recupera el efecto con memoria acotada:
    # a lo sumo COLA_MAX pedidos esperan, y el que espera una foto idéntica
    # la saca de la caché (que escribe el hilo) en vez de volver a pagarla.
    if _saturado():
        raise _503("el servidor está degradado; reintentá más tarde", 30)

    turno = await _esperar_cupo(huella)
    if turno == "cache":
        respuesta = _cache_leer(huella)
        if respuesta is not None:
            return JSONResponse(_publica(_traza_cache(respuesta), contexto))
        # Entre el aviso y la lectura la caché se vació (rarísimo: CACHE_MAX
        # entradas nuevas en milisegundos). Antes que complicar la cola:
        raise _503("el servidor está ocupado; reintentá en un momento")

    # Cupo tomado. El servicio pudo degradarse mientras esperábamos: el
    # techo cuenta el perdido ANTES de soltar el cupo, así que acá la
    # pérdida ya es visible y devolver el cupo es seguro.
    if _saturado():
        _cupos.release()
        raise _503("el servidor está degradado; reintentá más tarde", 30)

    respuesta = await _correr_con_cupo(datos, contexto, verificar, huella, perfil)
    return JSONResponse(_publica(respuesta, contexto))


async def _correr_con_cupo(datos, contexto, verificar, huella, perfil=None, funcion=None, *, pedido_consumo=None):
    """Corre el pipeline con el cupo YA tomado, fuera del event loop.

    funcion: callable sin argumentos que reemplaza a procesar() (lo usa
    /comparar, que comparte cupo, cola, techo y caché con /clasificar)."""
    # El cupo lo suelta EL PRIMERO que llegue: el hilo al terminar, o el techo
    # si el trabajo se colgó. Nunca los dos (BoundedSemaphore explotaría).
    soltado = threading.Lock()
    estado_cupo = {"suelto": False}

    def soltar_cupo(por_techo=False):
        # Marcar el trabajo como perdido y contarlo tiene que pasar ADENTRO
        # del mismo lock: si se contara después de soltar el lock, un trabajo
        # que termina justo en el medio vería el cupo ya suelto y restaría un
        # perdido que todavía no se sumó. El max(0, ...) lo dejaría en cero y
        # después el techo sumaría uno que ya nadie va a restar: un perdido
        # fantasma para siempre. Con ABANDONO_MAX=1 eso es 503 permanente.
        # Contar ANTES de soltar el cupo además ordena bien la admisión: quien
        # entra ve la pérdida antes de ver el cupo libre.
        with soltado:
            if estado_cupo["suelto"]:
                return False
            estado_cupo["suelto"] = True
            if por_techo:
                with _perdidos["lock"]:
                    _perdidos["vivos"] += 1
                    _perdidos["total"] += 1
        _cupos.release()
        # El log va al final y envuelto: si explotara (stdout cerrado,
        # colector caído) el cupo ya quedó devuelto. Al revés era 503
        # permanente otra vez.
        if por_techo:
            try:
                print(f"[ojo] trabajo abandonado tras {TECHO_TRABAJO}s; "
                      f"se devolvió el cupo (perdidos={_perdidos['total']})",
                      flush=True)
            except Exception:      # noqa: BLE001 - loguear nunca puede romper
                pass
        return True

    techo = threading.Timer(TECHO_TRABAJO, soltar_cupo, kwargs={"por_techo": True})
    techo.daemon = True
    techo.start()

    def trabajo():
        # El cupo se suelta acá, en el hilo, para que siga tomado si la
        # corrutina que espera se cancela (cliente que corta la conexión):
        # cancelar el await NO corta el hilo, que sigue quemando CPU.
        try:
            respuesta = funcion() if funcion is not None else procesar(datos, contexto, verificar)
            # La caché se escribe ACÁ, en el hilo y antes de soltar el cupo:
            # si el cliente abortó, la corrutina ya no está para guardarla, y
            # el reintento de la misma foto tiene que encontrar el resultado
            # (es el caso abortar+reintentar del demo). Nunca puede romper el
            # retorno de un resultado bueno.
            try:
                _cache_guardar(huella, respuesta)
            except Exception:  # noqa: BLE001 - cachear nunca puede romper
                pass
            return respuesta
        finally:
            techo.cancel()
            # Si el techo ya lo había dado por perdido, al terminar devuelve
            # su lugar de reserva: el pool vuelve a tener aire.
            if not soltar_cupo():
                with _perdidos["lock"]:
                    _perdidos["vivos"] = max(0, _perdidos["vivos"] - 1)

    # El pipeline es sincrónico y tarda 25-60 s: fuera del event loop, o
    # bloquea /salud, la portada y cualquier otro pedido mientras se ejecuta.
    # Se usa el pool propio (y no asyncio.to_thread) para poder preguntarle al
    # future si el trabajo llegó a arrancar: si se cancela mientras todavía
    # estaba encolado, el finally de trabajo() nunca se ejecuta y el cupo se
    # perdería para siempre.
    def ejecutar():
        with modos.usar(perfil, pedido_consumo=pedido_consumo):
            return trabajo()

    try:
        tarea = _pool.submit(ejecutar)
    except RuntimeError:
        techo.cancel()
        soltar_cupo()
        raise _503("el servidor se está apagando", 15)
    try:
        return await asyncio.wrap_future(tarea)
    except asyncio.CancelledError:
        # cancel() devuelve True solo si seguía en la cola: ahí es seguro
        # soltar, porque trabajo() no va a ejecutar nunca. Si devuelve False ya
        # arrancó y lo suelta su propio finally.
        if tarea.cancel():
            techo.cancel()
            soltar_cupo()
        raise


# ---- Comparar dos fotos (#205) ---------------------------------------------
def _comparar_sync(datos_a, datos_b):
    """Compara dos fotos fuera del event loop. Misma contabilidad de costo y
    tokens que procesar(); sin modelo local."""
    verificador.costo_reset()
    verificador.tokens_reset()
    img_a = _abrir_imagen(datos_a)
    img_b = _abrir_imagen(datos_b)
    if not _hay_cuota():
        raise _503(MOTIVO_CUOTA + "; la comparación necesita lectores de visión", 3600)
    r = comparador.comparar(img_a, img_b)
    r["tipo"] = "comparacion"
    r["costo_api"] = verificador.costo_total()
    r.update(verificador.tokens_total())
    return r


def _publica_comparacion(r, perfil):
    """Forma pública: veredicto, motivo y las lecturas, nada más."""
    def _lectura(l):
        return {"modelo": l.get("modelo"), "ok": l.get("ok"), "misma": l.get("misma"),
                "motivo": _sanear_motivo(l.get("motivo"))}
    return {
        "version": VERSION_API,
        "misma": r["misma"],
        "motivo": _sanear_motivo(r.get("motivo")) or None,
        "modelos": [_lectura(l) for l in r.get("lecturas") or []],
        "arbitro": _lectura(r["arbitro"]) if r.get("arbitro") else None,
        **perfil.metadatos(),
        "costo_api": r.get("costo_api", 0),
        "tokens_api": r.get("tokens_api", 0),
        "tokens_api_completos": r.get("tokens_api_completos", True),
    }


@app.post("/comparar")
@app.post("/comparar/")
async def comparar_fotos(request: Request, file_a: UploadFile = File(...),
                         file_b: UploadFile = File(...),
                         modo: Any = Form("alto", description="Modo de análisis: bajo, medio o alto.")):
    """¿Las dos fotos muestran la misma escena? Mismo cupo, cola y caché que
    /clasificar; no hay lectura local que publicar."""
    perfil = await _perfil_formulario(request)
    datos_a = await _leer_acotado(file_a)
    datos_b = await _leer_acotado(file_b)
    if not verificador.disponible():
        raise _503("la comparación necesita lectores de visión y no hay clave configurada", 30)
    huella = hashlib.sha256(b"comparar\0" + datos_a + b"\0" + datos_b + json.dumps(
        [perfil.modo, perfil.version], separators=(",", ":")).encode()).hexdigest()
    respuesta = _cache_leer(huella)
    if respuesta is not None:
        return JSONResponse(_publica_comparacion(respuesta, perfil))
    if _saturado():
        raise _503("el servidor está degradado; reintentá más tarde", 30)
    turno = await _esperar_cupo(huella)
    if turno == "cache":
        respuesta = _cache_leer(huella)
        if respuesta is not None:
            return JSONResponse(_publica_comparacion(respuesta, perfil))
        raise _503("el servidor está ocupado; reintentá en un momento")
    if _saturado():
        _cupos.release()
        raise _503("el servidor está degradado; reintentá más tarde", 30)
    try:
        respuesta = await _correr_con_cupo(
            None, "", "1", huella, perfil,
            funcion=lambda: _comparar_sync(datos_a, datos_b))
    except comparador.ComparacionNoDisponibleError as e:
        raise _503("no se pudo comparar: " + str(e)[:120], 15)
    return JSONResponse(_publica_comparacion(respuesta, perfil))


# ---- Vehículos: patente por recorte y veredicto de escena (#215, #216) ----
def _vehiculo_sync(datos_lista, contexto, lectura_chapas=True):
    """Lee las chapas y arma el veredicto de escena fuera del event loop.
    Misma contabilidad de costo y tokens que procesar(); sin modelo local."""
    verificador.costo_reset()
    verificador.tokens_reset()
    imgs = [_abrir_imagen(d) for d in datos_lista]
    if not _hay_cuota():
        raise _503(MOTIVO_CUOTA + "; la lectura de vehículos necesita lectores de visión", 3600)
    r = {"tipo": "vehiculo", "fotos": [{"chapas": [], "patente": None, "motivo": "lectura de chapas no disponible"}
                                       for _ in imgs],
         "patente": None, "motivo": "lectura de chapas no disponible", "lectores": [], "detector": None, "ocr": None}
    if lectura_chapas and patentes.disponible():
        r.update(patentes.analizar(imgs))
    try:
        r["escena"] = vehiculo.escena(imgs, contexto)
        if patentes.chapas_distintas_entre_fotos(r["fotos"]):
            # El desacuerdo impide corroborar la identidad del vehículo principal.
            if r["escena"].get("mismo_vehiculo") == "si":
                r["escena"]["mismo_vehiculo"] = "duda"
            for campo in ("marca", "modelo"):
                r["escena"][campo] = None
                r["escena"]["en_duda"].pop(campo, None)
    except ValueError as e:
        r["escena"] = None
        r["escena_error"] = str(e)[:120]
    r["costo_api"] = verificador.costo_total()
    r.update(verificador.tokens_total())
    return r


def _publica_vehiculo(r, perfil):
    """Forma pública: chapas por foto, patente del conjunto y escena."""
    def _chapa(c):
        return {"caja": c.get("caja"), "ancho_px": c.get("ancho_px"),
                "confianza_deteccion": c.get("confianza_deteccion"),
                "lecturas": c.get("lecturas") or {}, "ocr_local": c.get("ocr_local"),
                "patente": c.get("patente"), "fuentes": c.get("fuentes", 0),
                "legible": bool(c.get("legible")), "motivo": _sanear_motivo(c.get("motivo")) or None}
    escena = r.get("escena")
    if escena:
        escena = dict(escena)
        escena["revisiones"] = [{"modelo": x.get("modelo"), "ok": x.get("ok"),
                                 "motivo": _sanear_motivo(x.get("motivo")) or None}
                                for x in escena.get("revisiones") or []]
    return {
        "version": VERSION_API,
        "fotos": [{"chapas": [_chapa(c) for c in f.get("chapas") or []],
                   "patente": f.get("patente"), "motivo": _sanear_motivo(f.get("motivo")) or None}
                  for f in r.get("fotos") or []],
        "patente": r.get("patente"),
        "motivo": _sanear_motivo(r.get("motivo")) or None,
        "lectores": r.get("lectores") or [],
        "escena": escena,
        **({"escena_error": r["escena_error"]} if r.get("escena_error") else {}),
        **perfil.metadatos(),
        "costo_api": r.get("costo_api", 0),
        "tokens_api": r.get("tokens_api", 0),
        "tokens_api_completos": r.get("tokens_api_completos", True),
    }


@app.post("/vehiculo")
@app.post("/vehiculo/")
async def vehiculo_fotos(request: Request, file: UploadFile = File(...),
                         file_b: UploadFile | None = File(None),
                         contexto: str = Form(""),
                         modo: Any = Form("alto", description="Modo de análisis: bajo, medio o alto.")):
    """Patente por recorte y veredicto de escena para un reporte de vehículo
    (una o dos fotos). Mismo cupo, cola, techo y caché que /clasificar."""
    perfil = await _perfil_formulario(request)
    datos = [await _leer_acotado(file)]
    if file_b is not None and file_b.filename:
        datos.append(await _leer_acotado(file_b))
    contexto = (contexto or "").strip()[:300]
    if not verificador.disponible():
        raise _503("la lectura de vehículos necesita lectores de visión y no hay clave configurada", 30)
    huella = hashlib.sha256(b"vehiculo\0" + b"\0".join(datos) + b"\0" + json.dumps(
        [contexto, perfil.modo, perfil.version], separators=(",", ":")).encode()).hexdigest()
    respuesta = _cache_leer(huella)
    if respuesta is not None:
        return JSONResponse(_publica_vehiculo(respuesta, perfil))
    if _saturado():
        raise _503("el servidor está degradado; reintentá más tarde", 30)
    turno = await _esperar_cupo(huella)
    if turno == "cache":
        respuesta = _cache_leer(huella)
        if respuesta is not None:
            return JSONResponse(_publica_vehiculo(respuesta, perfil))
        raise _503("el servidor está ocupado; reintentá en un momento")
    if _saturado():
        _cupos.release()
        raise _503("el servidor está degradado; reintentá más tarde", 30)
    respuesta = await _correr_con_cupo(
        None, "", "1", huella, perfil,
        funcion=lambda: _vehiculo_sync(datos, contexto))
    return JSONResponse(_publica_vehiculo(respuesta, perfil))


# ---- Lote de vehículos: una serie de fotos por vehículo ----
async def _fotos_numeradas(request):
    """foto_1, foto_2... Cada una con su nombre: el intermediario web rearma el
    formulario por nombre de campo y de los repetidos deja uno solo."""
    formulario = await request.form()
    numeradas = sorted((int(k[5:]), v) for k, v in formulario.multi_items() if re.fullmatch(r"foto_[1-9]\d?", k))
    if not 1 <= len(numeradas) <= vehiculo_lote.MAX_FOTOS or len({n for n, _ in numeradas}) != len(numeradas):
        raise HTTPException(422, f"Mandá entre 1 y {vehiculo_lote.MAX_FOTOS} fotos: foto_1, foto_2 y así.")
    if any(isinstance(v, str) for _, v in numeradas):
        raise HTTPException(422, "Cada foto tiene que ser un archivo.")
    return [await _leer_acotado(v) for _, v in numeradas]


def _lote_sync(datos, contexto):
    verificador.costo_reset()
    verificador.tokens_reset()
    imgs = [_abrir_imagen(d) for d in datos]
    if not _hay_cuota():
        raise _503(MOTIVO_CUOTA + "; la lectura de vehículos necesita lectores de visión", 3600)
    r = {"tipo": "vehiculo_lote", **vehiculo_lote.analizar(imgs, contexto)}
    r["costo_api"] = verificador.costo_total()
    r.update(verificador.tokens_total())
    return r


@app.post("/vehiculo/lote")
@app.post("/vehiculo/lote/", include_in_schema=False)
async def vehiculo_lote_fotos(request: Request, contexto: str = Form(""),
                              modo: Any = Form("alto", description="Modo de análisis: bajo, medio o alto.")):
    """Todas las fotos de un reporte. Devuelve un juego por vehículo con patente,
    con los demás vehículos y chapas desenfocados (JPEG en base64)."""
    perfil = await _perfil_formulario(request)
    datos = await _fotos_numeradas(request)
    contexto = (contexto or "").strip()[:300]
    if not verificador.disponible() or not vehiculo_lote.disponible():
        raise _503("la separación de vehículos no está disponible", 30)
    huella = hashlib.sha256(b"lote\0" + b"\0".join(datos) + contexto.encode()).hexdigest()
    if _saturado():
        raise _503("el servidor está degradado; reintentá más tarde", 30)
    if await _esperar_cupo(huella) == "cache":
        raise _503("el servidor está ocupado; reintentá en un momento")
    if _saturado():
        _cupos.release()
        raise _503("el servidor está degradado; reintentá más tarde", 30)
    r = await _correr_con_cupo(None, "", "1", huella, perfil, funcion=lambda: _lote_sync(datos, contexto))
    vehiculos = [dict(v, motivo=_sanear_motivo(v.get("motivo")) or None) for v in r["vehiculos"]]
    return JSONResponse({"version": VERSION_API, **{k: v for k, v in r.items() if k != "tipo"},
                         "vehiculos": vehiculos, **perfil.metadatos()})


_sellos = asyncio.Semaphore(2)


@app.post("/vehiculo/sello")
@app.post("/vehiculo/sello/", include_in_schema=False)
async def vehiculo_sello(request: Request, texto: str = Form(...)):
    """Agrega debajo de cada foto una franja con el texto (dirección, fecha y hora).
    No consulta modelos."""
    lineas = [l.strip() for l in (texto or "").splitlines() if l.strip()][:3]
    if not lineas:
        raise HTTPException(422, "Falta el texto del sello.")
    datos = await _fotos_numeradas(request)

    def trabajo():
        return [vehiculo_lote.codificar(vehiculo_lote.sellar(i, lineas)) for i in map(_abrir_imagen, datos)]

    async with _sellos:
        imagenes = await asyncio.to_thread(trabajo)
    return JSONResponse({"version": VERSION_API, "imagenes": imagenes})


# ---- Trabajos asíncronos ---------------------------------------------------
# Registro en memoria: id -> trabajo. Lo tocan SOLO corrutinas del event loop
# (los endpoints y la tarea de cada trabajo), así que no lleva lock. Un
# reinicio del servidor lo pierde entero: el cliente trata el 404 como
# "reenviá la foto" (documentado en la portada y el README).
_trabajos = collections.OrderedDict()


def _trabajos_pendientes():
    return [t for t in _trabajos.values()
            if t["estado"] in ("en_cola", "procesando")]


def _podar_trabajos():
    """Vence terminados por TTL y aplica el techo de retenidos. Nunca toca
    pendientes: un trabajo aceptado siempre llega a listo o error."""
    ahora = time.monotonic()
    vencidos = [tid for tid, t in _trabajos.items()
                if t["estado"] in ("listo", "error", "cancelado")
                and ahora - t["fin"] > TRABAJO_TTL]
    for tid in vencidos:
        del _trabajos[tid]
    # El techo desaloja por hora de FINALIZACIÓN, no por orden de creación:
    # un trabajo viejo que recién termina no puede ser el primero en caer
    # antes de que su dueño lo pase a buscar.
    terminados = sorted((tid for tid, t in _trabajos.items()
                         if t["estado"] in ("listo", "error", "cancelado")),
                        key=lambda tid: _trabajos[tid]["fin"])
    for tid in terminados[:max(0, len(terminados) - TRABAJOS_LISTOS_MAX)]:
        del _trabajos[tid]


def _posicion_trabajo(t):
    """1 = el próximo en entrar. Cuenta solo los que siguen en cola delante."""
    pos = 1
    for otro in _trabajos.values():
        if otro is t:
            break
        if otro["estado"] == "en_cola":
            pos += 1
    return pos


async def _correr_trabajo(t):
    """Vida completa de un trabajo: espera su turno, se ejecuta el pipeline y deja
    el resultado (o el error) en el registro. Nunca levanta hacia afuera salvo
    la cancelación del apagado."""
    try:
        turno = await _esperar_cupo(t["huella"], tipo="trabajo")
        if turno == "cupo":
            # Mismo chequeo que el camino sincrónico: el servicio pudo
            # degradarse mientras esperábamos el turno.
            if _saturado():
                _cupos.release()
                raise _503("el servidor está degradado; reintentá más tarde", 30)
            t["estado"] = "procesando"
            datos, t["datos"] = t["datos"], None
            # Techo del TRABAJO, además del techo del cupo: si el hilo queda
            # trabado, el watchdog devuelve el cupo pero esta corrutina
            # seguiría esperando el future para siempre y el trabajo quedaría
            # "procesando" eterno, reteniendo su registro. Pasado el techo,
            # el trabajo muere con error aunque el hilo siga por ahí.
            respuesta = await asyncio.wait_for(
                _correr_con_cupo(datos, t["contexto"], t["verificar"],
                                 t["huella"], t.get("perfil"),
                                 pedido_consumo=(t.get("consumo_api") or {}).get("pedido")),
                TECHO_TRABAJO + 30)
        else:
            # "cache": un pedido idéntico terminó mientras esperábamos.
            respuesta = _cache_leer(t["huella"])
            if respuesta is None:
                raise _503("el servidor está ocupado; reintentá en un momento")
            respuesta = _traza_cache(respuesta, (t.get("consumo_api") or {}).get("pedido"))
        t["resultado"] = _publica(respuesta, t["contexto"])
        t["estado"] = "listo"
    except HTTPException as e:
        t["estado"], t["detalle"] = "error", e.detail
    except asyncio.TimeoutError:
        t["estado"], t["detalle"] = "error", "el análisis superó el tiempo máximo"
    except asyncio.CancelledError:
        # Dos motivos posibles: el cliente canceló el trabajo (el estado ya
        # dice "cancelado"; se respeta) o el servidor se está apagando (el
        # registro muere con el proceso igual, pero que no quede
        # "procesando" si alguien consulta en la ventana final).
        if t["estado"] != "cancelado":
            t["estado"], t["detalle"] = "error", "el servidor se está apagando"
        raise
    except Exception:  # noqa: BLE001 - un trabajo jamás muere sin estado final
        t["estado"], t["detalle"] = "error", "falla interna al procesar la foto"
    finally:
        t["fin"] = time.monotonic()
        t["datos"] = None
        _podar_trabajos()


@app.post("/trabajos")
@app.post("/trabajos/")
async def crear_trabajo(request: Request, file: UploadFile = File(...),
                        verificar: str = "auto", contexto: str = Form(""),
                        modo: Any = Form("alto", description="Modo de análisis: bajo, medio, alto o prueba.")):
    perfil = await _perfil_formulario(request, admite_prueba=True)
    datos = await _leer_acotado(file)
    contexto = (contexto or "").strip()[:CONTEXTO_MAX]
    huella = modos.identidad(datos, contexto, verificar, perfil)
    # Foto ya resuelta: el resultado va en la misma respuesta, sin crear ni
    # retener registro (repetir una foto cacheada no debe ocupar memoria).
    respuesta = _cache_leer(huella)
    if respuesta is not None:
        return JSONResponse({"trabajo": None, "estado": "listo",
                             **perfil.metadatos(), "resultado": _publica(_traza_cache(respuesta), contexto)})
    if _saturado():
        raise _503("el servidor está degradado; reintentá más tarde", 30)
    _podar_trabajos()
    pendientes = _trabajos_pendientes()
    if len(pendientes) >= TRABAJOS_MAX:
        raise _503("no hay lugar en la cola de trabajos; reintentá en un rato", 30)
    ip = _ip_cliente(request)
    if sum(1 for p in pendientes if p["ip"] == ip) >= TRABAJOS_POR_IP:
        raise HTTPException(
            429, "demasiados trabajos pendientes desde esta dirección; "
                 "esperá a que terminen antes de mandar más",
            headers={"Retry-After": "30"})
    tid = secrets.token_urlsafe(16)
    t = {"id": tid, "ip": ip, "estado": "en_cola", "creado": time.monotonic(),
         "fin": None, "resultado": None, "detalle": None, "datos": datos,
         "contexto": contexto, "verificar": verificar, "huella": huella, "perfil": perfil}
    if perfil.modo == "prueba":
        t["consumo_api"] = {"pedido": secrets.token_hex(12), "intentos": None}
    _trabajos[tid] = t
    # La referencia a la tarea vive en el registro: sin ella, una excepción
    # en una tarea ya recolectada se loguea como "never retrieved".
    t["tarea"] = asyncio.create_task(_correr_trabajo(t))
    return JSONResponse(_estado_trabajo(tid), status_code=202)


def _estado_trabajo(tid):
    _podar_trabajos()
    t = _trabajos.get(tid)
    if t is None:
        raise HTTPException(404, "trabajo desconocido o vencido; reenviá la foto")
    r = {"trabajo": tid, "estado": t["estado"]}
    if t.get("perfil"):
        r.update(t["perfil"].metadatos())
    if t["estado"] == "en_cola":
        r["posicion"] = _posicion_trabajo(t)
    elif t["estado"] == "listo":
        r["resultado"] = revision_publica.completar_historico(t["resultado"])
    elif t["estado"] in ("error", "cancelado"):
        r["detail"] = t["detalle"]
    if "consumo_api" in t and t["estado"] != "listo":
        r["consumo_api"] = t["consumo_api"]
        if t["estado"] == "cancelado":
            r["consumo_api"] = dict(t["consumo_api"], intentos=0)
    return r


def _cancelar_trabajo(tid):
    """Cancela un trabajo QUE TODAVÍA NO ARRANCÓ. Uno en análisis no se puede
    frenar (el hilo ya está quemando CPU y llamadas pagas): 409, y el cliente
    decide si sigue esperando el resultado. Cancelar libera al instante el
    lugar de pendientes (global y por IP) y los bytes de la foto."""
    t = _trabajos.get(tid)
    if t is None:
        raise HTTPException(404, "trabajo desconocido o vencido")
    if t["estado"] == "procesando":
        raise HTTPException(409, "el análisis ya arrancó; no se puede cancelar")
    if t["estado"] == "en_cola":
        # El estado se marca ANTES de cancelar la tarea: su manejador de
        # CancelledError distingue por esto una cancelación pedida de un
        # apagado del servidor. fin y datos se fijan ACÁ y no solo en el
        # finally de la tarea: una tarea cancelada antes de su primer paso
        # nunca ejecuta ese finally, y sin esto el registro quedaría sin
        # fecha de vencimiento reteniendo la foto.
        t["estado"], t["detalle"] = "cancelado", "cancelado por el cliente"
        t["fin"], t["datos"] = time.monotonic(), None
        tarea = t.get("tarea")
        if tarea is not None:
            tarea.cancel()
        return {"trabajo": tid, "estado": "cancelado"}
    # listo / error / cancelado: borrar el registro alcanza
    del _trabajos[tid]
    return {"trabajo": tid, "estado": "eliminado"}


@app.delete("/trabajos")
@app.delete("/trabajos/")
async def cancelar_trabajo_query(id: str = ""):
    if not id:
        raise HTTPException(400, "falta el parámetro id")
    return _cancelar_trabajo(id)


@app.delete("/trabajos/{tid}")
async def cancelar_trabajo(tid: str):
    return _cancelar_trabajo(tid)


# Alias con POST: hay proxies que rebotan DELETE de plano (el nginx del
# despliegue público devuelve 405 antes de llegar al forwarder). La portada
# usa SIEMPRE esta forma; DELETE queda para consumidores directos. Queda
# fuera de las guardas del middleware a propósito, igual que el GET: el id
# impredecible es la autorización y cancelar no cuesta nada.
@app.post("/trabajos/cancelar")
@app.post("/trabajos/cancelar/")
async def cancelar_trabajo_post(id: str = ""):
    if not id:
        raise HTTPException(400, "falta el parámetro id")
    return _cancelar_trabajo(id)


# El alias con query string va ANTES que el segmento dinámico y existe porque
# el despliegue público pasa por un forwarder que solo rutea subcarpetas
# fijas: /trabajos/abc123 jamás le llegaría, /trabajos/?id=abc123 sí.
@app.get("/trabajos")
@app.get("/trabajos/")
async def ver_trabajo_query(id: str = ""):
    if not id:
        raise HTTPException(400, "falta el parámetro id")
    return _estado_trabajo(id)


@app.get("/trabajos/{tid}")
async def ver_trabajo(tid: str):
    return _estado_trabajo(tid)


@app.get("/", response_class=HTMLResponse)
def portada():
    return PAGINA


PAGINA = r"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Ojo Urbano · clasificador de incidencias urbanas</title>
<style>
  :root{color-scheme:light dark;--bg:#f5f6f3;--surface:#fff;--soft:#f0f3ef;
    --ink:#202b25;--muted:#59665e;--line:#dce2dc;--line2:#b2bdb4;
    --accent:#196941;--accent-soft:#eaf3ed;--on-accent:#fff;--shadow:0 3px 16px #162a1b06}
  *{box-sizing:border-box}
  body{margin:0;min-height:100vh;background:var(--bg);color:var(--ink);
    font:15px/1.6 system-ui,-apple-system,"Segoe UI",Roboto,Inter,sans-serif}
  button,input,select{font:inherit}
  button,select,summary{cursor:pointer}
  button:disabled,select:disabled{cursor:default;opacity:.55}
  :focus-visible{outline:3px solid var(--accent);outline-offset:4px}
  .wrap{max-width:1120px;margin:auto;padding:48px 32px 64px}
  .masthead{max-width:800px;margin-bottom:32px}
  .marca{display:flex;align-items:center;gap:12px;margin-bottom:24px}
  .marca b{font-size:14px;letter-spacing:.09em;text-transform:uppercase}
  .demo{font-size:11px;font-weight:600;color:var(--accent);border:1px solid var(--line);
    border-radius:20px;padding:3px 9px;background:var(--surface)}
  h1{font-size:clamp(28px,4vw,42px);font-weight:650;line-height:1.15;letter-spacing:-.035em;margin:0 0 18px}
  .sub{color:var(--muted);max-width:690px;margin:0;font-size:16px}
  .privacidad{font-size:12px;color:var(--muted);margin:16px 0 0;max-width:670px}
  .carga{background:var(--surface);border:1px solid var(--line);border-radius:16px;
    padding:24px;box-shadow:var(--shadow)}
  .seccion-titulo{font-size:17px;font-weight:650;letter-spacing:-.015em;margin:0 0 16px}
  #drop{border:1px dashed var(--line2);border-radius:12px;background:var(--soft);
    padding:30px 20px;text-align:center;cursor:pointer}
  #drop:hover,#drop.over{border-color:var(--accent);background:var(--accent-soft)}
  #drop p{margin:4px 0;color:var(--muted);font-size:13px}
  #drop strong{display:block;color:var(--ink);font-size:18px;font-weight:600}
  .elegir{display:inline-block;border:1px solid var(--line2);border-radius:7px;
    padding:6px 14px;margin:12px 0 4px;font-size:13px;font-weight:600;background:var(--surface)}
  .config{display:grid;grid-template-columns:200px minmax(0,1fr);gap:12px 24px;margin-top:24px}
  .config label{display:block;font-size:13px;font-weight:600;margin-bottom:6px}
  select{max-width:100%;min-width:0;padding:9px 30px 9px 12px;border:1px solid var(--line2);
    border-radius:8px;background:var(--surface);color:var(--ink)}
  #modo-general{width:100%}
  #modo-ayuda,#modo-estado,.modo-nota{font-size:12px;color:var(--muted)}
  #modo-ayuda{margin:0;align-self:center}
  #modo-estado{grid-column:1/-1;margin:0}
  #modo-estado:empty{display:none}
  .err{display:none;padding:14px 16px;margin:16px 0;border:1px solid var(--line2);
    border-left:3px solid var(--ink);border-radius:8px;background:var(--surface);font-size:13px}
  .barra{display:none;position:sticky;top:0;z-index:5;margin:24px 0 0;padding:16px;
    border:1px solid var(--line);border-radius:12px;background:var(--surface);box-shadow:var(--shadow);gap:14px;flex-direction:column}
  .barra.on{display:flex}
  .fila{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
  .btn,.copyjson,.copiabtn,.tab{border:1px solid var(--line);border-radius:8px;
    background:var(--surface);color:var(--ink);padding:9px 12px;font-size:13px;font-weight:550;min-height:40px}
  .btn:hover:not(:disabled),.copyjson:hover,.copiabtn:hover,.tab:hover{border-color:var(--accent);background:var(--accent-soft)}
  .btn.primario,.tab.active{background:var(--accent);border-color:var(--accent);color:var(--on-accent)}
  .btn.primario:hover:not(:disabled),.tab.active:hover{background:var(--accent);filter:brightness(.94)}
  .leyenda{display:flex;gap:16px;flex-wrap:wrap;font-size:12px;color:var(--muted)}
  .leyenda b{color:var(--ink);font-variant-numeric:tabular-nums}
  .lej{display:inline-flex;align-items:center;gap:6px}
  .pip{width:8px;height:8px;border:1px solid var(--line2);border-radius:50%;flex:none}
  .pip.cola{background:var(--line2)}
  .pip.proc{background:var(--accent);border-color:var(--accent)}
  .pip.ok{background:var(--accent-soft);border:2px solid var(--accent)}
  .pip.mal{border-radius:2px;background:var(--ink);border-color:var(--ink)}
  .ptrack{height:4px;background:var(--soft);border-radius:2px;overflow:hidden}
  .pfill{height:100%;width:0%;background:var(--accent)}
  #tarjetas{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));align-items:start;gap:24px;margin-top:24px}
  #tarjetas:empty{margin-top:0}
  .tar{min-width:0;border:1px solid var(--line);border-radius:14px;background:var(--surface);overflow:hidden;box-shadow:var(--shadow)}
  .tar.activa{border-color:var(--accent)}
  .tar.fallida{border-color:var(--muted)}
  .miniatura{position:relative;background:var(--soft)}
  .miniatura img{display:block;width:100%;height:240px;object-fit:contain;cursor:zoom-in}
  .miniatura img:focus-visible{outline-offset:-5px}
  .puesto,.quitarbtn{position:absolute;top:12px;display:flex;align-items:center;justify-content:center;
    height:36px;min-width:36px;border-radius:20px;background:#202b25e8;color:#fff;font-size:12px;border:1px solid #ffffff40}
  .puesto{right:12px;padding:0 10px;font-variant-numeric:tabular-nums}
  .quitarbtn{left:12px;font-size:18px}
  .velo{position:absolute;inset:0;background:#202b2526;display:flex;align-items:center;justify-content:center;pointer-events:none}
  .spin,.spinmini{border:2px solid var(--line2);border-top-color:var(--accent);border-radius:50%;width:12px;height:12px;flex:none}
  .velo .spin{width:28px;height:28px;background:var(--surface)}
  .banda{display:flex;align-items:center;flex-wrap:wrap;gap:8px;padding:12px 20px;
    font-size:12px;font-weight:600;border-bottom:1px solid var(--line);background:var(--soft)}
  .banda .der{margin-left:auto;color:var(--muted);font-weight:400;font-variant-numeric:tabular-nums}
  .banda.proc{background:var(--accent-soft);color:var(--accent)}
  .banda.mal{border-left:3px solid var(--ink)}
  .tarbody{padding:20px;display:flex;flex-direction:column;gap:14px}
  .tarnombre{font-size:12px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .modofoto{display:flex;align-items:center;flex-wrap:wrap;gap:8px;font-size:12px;color:var(--muted)}
  .modofoto select{font-size:13px;flex:1}
  .ctxlabel{display:block;font-size:12px;font-weight:600}
  .ctxfoto{width:100%;padding:10px 12px;border:1px solid var(--line2);border-radius:8px;
    background:var(--surface);color:var(--ink);font-size:14px}
  .ctxfoto::placeholder{color:var(--muted)}
  .ctxeco{font-size:12px;padding:10px 12px;border-radius:8px;background:var(--soft);color:var(--muted)}
  .ctxhint{font-size:12px;color:var(--muted);margin:12px 0 0}
  .tarres{display:flex;flex-direction:column;gap:14px;min-width:0}
  .resultado-cab{display:flex;align-items:start;justify-content:space-between;gap:12px;border-top:1px solid var(--line);padding-top:18px}
  .tarconcl{margin:0;font-size:19px;line-height:1.35;font-weight:650;letter-spacing:-.02em}
  .etiqueta{font-size:10px;text-transform:uppercase;letter-spacing:.1em;color:var(--muted);margin-bottom:6px}
  .grav{flex:none;display:flex;flex-direction:column;align-items:center;border:1px solid var(--line);
    border-radius:8px;padding:6px 10px;color:var(--accent);background:var(--accent-soft);font-size:11px}
  .grav b{font-size:18px;line-height:1.4;font-variant-numeric:tabular-nums}
  .estados{display:flex;flex-wrap:wrap;gap:6px}
  .estado{border:1px solid var(--line2);border-radius:5px;padding:3px 8px;font-size:11px;color:var(--muted)}
  .minicats{display:flex;flex-direction:column;gap:8px}
  .minicat{border:1px solid var(--line);border-radius:9px;padding:12px 14px;font-size:13px;background:var(--soft)}
  .minicat b{display:block;font-weight:600;font-size:14px}
  .minicat span{display:block;font-size:12px;color:var(--muted)}
  .minicat .campo{margin-top:6px;color:var(--ink);font-size:13px}
  .minicat.ctx{border-style:dashed;background:var(--surface)}
  .tardesc,.tarcontenedor{font-size:13px;color:var(--muted)}
  .descripcion{margin:0;font-size:14px;line-height:1.55;color:var(--ink);border-left:3px solid var(--accent);padding-left:12px}
  .tarcosto{font-size:11px;color:var(--muted);font-variant-numeric:tabular-nums}
  details.tardet{border-top:1px solid var(--line)}
  summary{color:var(--ink);font-size:13px;font-weight:550;padding:14px 0}
  .detbody{display:flex;flex-direction:column;gap:12px;min-width:0}
  .voto{font-size:12px;color:var(--muted)}
  .voto b{color:var(--ink);font-weight:600}
  .copyjson{align-self:flex-start}
  h4.mini{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);margin:8px 0 0}
  pre.json,pre.code{max-width:100%;overflow:auto;padding:16px;border:1px solid var(--line);border-radius:9px;
    background:var(--soft);color:var(--ink);font:12px/1.7 ui-monospace,SFMono-Regular,Consolas,monospace;margin:0}
  pre.json{max-height:280px}
  pre.code{display:none}
  pre.code.active{display:block}
  .reanalisar{display:flex;flex-wrap:wrap;gap:10px;border-top:1px solid var(--line);padding-top:16px;font-size:12px;color:var(--muted)}
  .reanalisar label{display:flex;flex-wrap:wrap;align-items:center;gap:8px;max-width:100%}
  .reanalisar p{flex-basis:100%;margin:0;font-size:12px}
  details.det{margin-top:40px;border-top:1px solid var(--line);padding-top:8px}
  details.det>summary{font-size:16px;padding:18px 0}
  details.det>.detbody{padding:8px 0 0}
  .apiintro,.apinota{font-size:13px;color:var(--muted);max-width:760px}
  .apiciclo{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:14px 0}
  .cicl{font:11px ui-monospace,SFMono-Regular,Consolas,monospace;border:1px solid var(--line);
    border-radius:5px;padding:5px 9px;background:var(--surface)}
  .ciclini,.ciclok{color:var(--accent);border-color:var(--accent)}
  .ciclf{font-size:12px;color:var(--muted)}
  .eps{border:1px solid var(--line);border-radius:10px;overflow:hidden}
  .ep1{display:grid;grid-template-columns:54px minmax(0,1fr);gap:6px 14px;padding:18px;background:var(--surface)}
  .ep1+.ep1{border-top:1px solid var(--line)}
  .met{font-size:10px;font-weight:700;padding:3px 6px;border:1px solid var(--line);border-radius:4px;text-align:center;align-self:start}
  .met-post{background:var(--accent-soft);color:var(--accent)}
  .ruta{font:12px/1.7 ui-monospace,SFMono-Regular,Consolas,monospace;align-self:center}
  .epdesc{grid-column:2;font-size:13px;color:var(--muted)}
  .epdesc b{color:var(--ink)}
  code{font: .92em ui-monospace,SFMono-Regular,Consolas,monospace}
  .tabs{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}
  .copiabtn{margin-left:auto}
  .tcod{border-collapse:collapse;font-size:12px;width:100%}
  .tcod td{padding:10px;border:1px solid var(--line);color:var(--muted)}
  .tcod td:first-child{font-family:ui-monospace,monospace;background:var(--soft);width:64px;color:var(--ink)}
  .tarbody,.banda,.epdesc,.ruta,.apinota,.voto,.apiintro,.err{overflow-wrap:anywhere}
  @media(prefers-color-scheme:dark){
    :root{--bg:#151a17;--surface:#1d2420;--soft:#252e28;--ink:#e6ece7;--muted:#abb9ae;
      --line:#354339;--line2:#63776a;--accent:#91d2aa;--accent-soft:#253e2e;--on-accent:#132a1c;--shadow:none}
  }
  @media(max-width:640px){
    .wrap{padding:28px 16px 40px}.masthead{margin-bottom:24px}.marca{margin-bottom:20px}
    .sub{font-size:15px}.carga{padding:18px}#drop{padding:24px 14px}#drop strong{font-size:16px}
    .config{grid-template-columns:minmax(0,1fr);gap:12px}#tarjetas{grid-template-columns:minmax(0,1fr);gap:20px}
    .barra{position:static;padding:12px}.fila .btn{flex:1 1 135px}.leyenda{gap:10px 14px}
    .tarbody{padding:16px}.banda{padding:12px 16px}.miniatura img{height:220px}
    .ctxfoto{font-size:16px}.ep1{padding:14px;gap:8px}.epdesc{grid-column:1/-1}
    .tab,.copiabtn{padding:8px 10px}.tarconcl{font-size:18px}
  }
</style></head>
<body><main class="wrap">
  <header class="masthead">
    <div class="marca"><b>Ojo Urbano</b><span class="demo">Demo pública</span></div>
    <h1>Una foto para entender<br>qué pasa en la calle.</h1>
    <p class="sub">Subí fotos de problemas en la vía pública y consultá qué reporte corresponde:
      basura, muebles abandonados, veredas rotas o vehículos sobre la ciclovía.</p>
    <p class="privacidad">La foto y su contexto se envían a modelos de terceros vía OpenRouter
      para la verificación cruzada. Las fotos se analizan de a una y los resultados aparecen acá.</p>
  </header>
  <div id="aviso" class="err" role="status"></div>
  <section class="carga" aria-labelledby="carga-titulo">
    <h2 id="carga-titulo" class="seccion-titulo">Probá con tus fotos</h2>
    <div id="drop" role="button" tabindex="0" aria-label="Elegir fotos para analizar">
      <p><strong>Arrastrá tus fotos acá</strong>o hacé clic para elegirlas</p>
      <span class="elegir" aria-hidden="true">Elegir fotos</span>
      <p>JPG, PNG o WEBP</p>
      <input id="file" type="file" accept="image/*" multiple hidden>
    </div>
    <p class="ctxhint">Antes de tocar Analizar, podés agregar contexto en cada tarjeta:
      contá lo que no se ve, como olores o presencia de ratas (hasta 2000 caracteres).</p>
    <div class="config">
      <div><label for="modo-general">Modo de análisis</label>
        <select id="modo-general" aria-describedby="modo-ayuda" autocomplete="off">
          <option value="bajo" disabled>Económico (no disponible)</option>
          <option value="medio" disabled>Equilibrado (no disponible)</option>
          <option value="alto">Completo</option>
          <option value="prueba" selected>Completo (prueba)</option>
        </select>
      </div>
      <p id="modo-ayuda">Las fotos empiezan en Completo (prueba), que evalúa categorías y muestra el costo de la API.
        Completo puede costar más.</p>
      <p id="modo-estado" role="status" aria-live="polite"></p>
    </div>
  </section>
  <div class="err" id="err" role="status"></div>

  <div class="barra" id="barra">
    <div class="fila">
      <button id="analizar" class="btn primario">Analizar</button>
      <button id="csvbtn" class="btn" disabled>Descargar CSV</button>
      <button id="jsonbtn" class="btn" disabled>Descargar JSON</button>
      <button id="limpiar" class="btn" disabled>Quitar terminadas</button>
      <button id="reerr" class="btn" style="display:none">Reintentar errores</button>
    </div>
    <div class="leyenda" id="leyenda" aria-live="polite"></div>
    <div class="ptrack" aria-hidden="true"><div class="pfill" id="pfill"></div></div>
  </div>

  <div id="tarjetas" role="region" aria-label="Fotos y resultados"></div>

  <details class="det">
    <summary>Para desarrolladores · API</summary>
    <div class="detbody">
      <div class="apiintro">Dos maneras de clasificar la misma foto: la <b>sincrónica</b> espera el
        resultado en la conexión y la <b>asíncrona</b> encola y se consulta por id (la recomendada
        para lotes: así funciona esta página). En las dos, el campo <b>contexto</b> viaja por foto,
        dentro del mismo multipart. Todas las rutas aceptan barra final.</div>

      <div class="apiciclo" aria-label="Ciclo de vida de un trabajo">
        <span class="cicl ciclini">POST /trabajos</span><span class="ciclf">›</span>
        <span class="cicl">en_cola</span><span class="ciclf">›</span>
        <span class="cicl">procesando</span><span class="ciclf">›</span>
        <span class="cicl ciclok">listo</span><span class="ciclf">o</span>
        <span class="cicl ciclmal">error</span><span class="ciclf">o</span>
        <span class="cicl ciclmal">cancelado</span>
      </div>

      <div class="eps">
        <div class="ep1"><span class="met met-post">POST</span>
          <code class="ruta" data-ep="clasificar"></code>
          <div class="epdesc">Una foto, esperando el resultado en la misma conexión (25-60 s).
            multipart/form-data con <b>file</b> (JPG/PNG/WEBP, máx. 10 MB), <b>contexto</b> opcional
            (máx. 2000 caracteres) y <b>modo</b>: bajo, medio, alto (predeterminado) o prueba. Ocupado: <code>503</code> con <b>Retry-After</b>.</div></div>
        <div class="ep1"><span class="met met-post">POST</span>
          <code class="ruta" data-ep="trabajos"></code>
          <div class="epdesc">Mismos campos, respuesta inmediata: <code>202 {"trabajo": id, "estado":
            "en_cola", "posicion": n}</code>. Una foto ya cacheada vuelve resuelta en el acto:
            <code>{"estado": "listo", "resultado": ...}</code>. Hay tope global y por IP de trabajos
            pendientes (<code>503</code>/<code>429</code> con <b>Retry-After</b>).</div></div>
        <div class="ep1"><span class="met met-get">GET</span>
          <code class="ruta" data-ep="consulta"></code>
          <div class="epdesc">Estado del trabajo. <code>en_cola</code> trae <b>posicion</b> (1 = el
            próximo); <code>listo</code> trae <b>resultado</b> con el contrato v4, idéntico al
            sincrónico; <code>error</code> trae <b>detail</b>. Un <code>404</code> indica que el
            trabajo ya no está disponible. En Completo (prueba), guardá el <code>202</code> y
            conciliá el consumo antes de reenviar la foto. Forma directa:
            <code>GET /trabajos/{id}</code>.</div></div>
        <div class="ep1"><span class="met met-post">POST</span>
          <code class="ruta" data-ep="cancelar"></code>
          <div class="epdesc">Cancela un trabajo que sigue en cola y libera su lugar al instante. Uno
            que ya está en análisis no se frena: <code>409</code>. Equivalente:
            <code>DELETE /trabajos/{id}</code>, para despliegues sin proxy que filtre métodos.</div></div>
        <div class="ep1"><span class="met met-post">POST</span>
          <code class="ruta" data-ep="comparar"></code>
          <div class="epdesc">Compará dos fotos con <b>POST /comparar</b>: enviá <b>file_a</b> y
            <b>file_b</b> en multipart/form-data. La respuesta indica <b>misma</b> y explica el <b>motivo</b>.</div></div>
        <div class="ep1"><span class="met met-get">GET</span>
          <code class="ruta" data-ep="salud"></code>
          <div class="epdesc">Estado del servicio: clases del modelo, si la verificación cruzada está
            activa y con qué modelos.</div></div>
      </div>

      <div class="apinota">El <b>contexto</b> tiene peso propio: si la foto no muestra lo que cuenta,
        el reclamo se arma con el texto y la foto queda marcada como no válida; lo que el texto
        describe y la foto no confirma vuelve aparte en <b>categorias_contexto</b>. Parámetro opcional
        <b>?verificar=</b> auto (default: verifica si hay clave de OpenRouter) · 1 (forzar) ·
        0 (sin verificación: respuesta degradada).</div>

      <div class="apinota"><b>Detalle de los problemas confirmados.</b> Solo <code>problemas[]</code>
        incluye los campos de retiro: <code>retiro_escombros.bolsas</code> (1 a 15, 0 para material suelto corroborado en Completo (prueba), o null);
        <code>retiro_muebles.objeto_tipo</code>, <code>objeto_tam</code> (chico o grande),
        <code>objeto_cant</code> (1 a 15 o null) y <code>objetos</code> (hasta 8 descripciones). Estos nombres de categoría
        corresponden al <code>key</code> de cada problema; los campos están en ese mismo objeto.
        <code>patente</code> se conserva cuando corresponde. Los detalles de retiro no se incluyen
        en <code>posibles</code> ni en <code>descartados_por_foto</code>.</div>

      <div class="tabs" id="tabs">
        <button class="tab active" data-l="curl">curl</button>
        <button class="tab" data-l="python">Python</button>
        <button class="tab" data-l="js">JavaScript</button>
        <button class="copiabtn" id="copiasnip">Copiar</button>
      </div>
      <pre class="code active" id="code-curl"></pre>
      <pre class="code" id="code-python"></pre>
      <pre class="code" id="code-js"></pre>

      <details class="codigos">
        <summary>Códigos de respuesta</summary>
        <table class="tcod">
          <tr><td>202</td><td>trabajo encolado; consultá el estado con el id</td></tr>
          <tr><td>400</td><td>falta el parámetro id, o la imagen no se pudo leer</td></tr>
          <tr><td>401</td><td>falta o no coincide X-Api-Token (solo si el operador configuró token)</td></tr>
          <tr><td>404</td><td>trabajo desconocido o vencido: reenviá la foto</td></tr>
          <tr><td>409</td><td>el análisis ya arrancó; no se puede cancelar</td></tr>
          <tr><td>413</td><td>la foto supera el tamaño máximo (10 MB)</td></tr>
          <tr><td>429</td><td>límite de pedidos o de trabajos por IP; reintentá según Retry-After</td></tr>
          <tr><td>503</td><td>servidor ocupado o cola llena; reintentá según Retry-After</td></tr>
        </table>
      </details>
    </div>
  </details>
</main>
<script>
const $=s=>document.querySelector(s);
// Prefijo-agnóstico: funciona en la raíz (http://localhost:8080/) y detrás de
// un proxy con prefijo (https://dominio/ojourbano/). Bajo prefijo, las rutas
// llevan barra final para que el proxy las sirva sin redirecciones (una 301
// convierte el POST en GET y rompe la subida). La consulta de trabajos va por
// query string (?id=) porque el proxy solo rutea subcarpetas fijas.
const O=location.origin+location.pathname.replace(/\/$/,'');
const SUF=location.pathname.replace(/\/$/,'')?'/':'';
const T=O+'/trabajos'+SUF;
const RUTAS={clasificar:O+'/clasificar'+SUF, trabajos:T, consulta:T+'?id=ID',
             cancelar:O+'/trabajos/cancelar'+SUF+'?id=ID', salud:O+'/salud'+SUF, comparar:O+'/comparar'+SUF};
document.querySelectorAll('.ruta').forEach(el=>{el.textContent=RUTAS[el.dataset.ep]||'';});
const GRAV={1:'registro',2:'leve',3:'típico',4:'grave',5:'crítico'};
const esc=s=>String(s??'').replace(/[&<>"']/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
const nombresModos={bajo:'Económico',medio:'Equilibrado',alto:'Completo',prueba:'Completo (prueba)'};
const MODO_DEMO='prueba';
const contextoLimitado=texto=>Array.from(texto.trim()).slice(0,2000).join('');
let perfilesModos={};
const modoBloqueado=modo=>perfilesModos[modo]?.disponible===false;
function opcionesModos(valor){
  return Object.entries(nombresModos).map(([k,n])=>
    `<option value="${k}" ${k===valor?'selected':''} ${modoBloqueado(k)?'disabled':''}>${n}${modoBloqueado(k)?' (no disponible)':!perfilesModos[k]?' (sin verificar)':''}</option>`).join('');
}
async function actualizarModos(){
  try{
    const r=await fetch(RUTAS.salud,{cache:'no-store',signal:AbortSignal.timeout(10000)});
    if(!r.ok)throw new Error('salud');
    const d=await r.json();
    if(!Array.isArray(d.modos_analisis))throw new Error('perfiles');
    perfilesModos=Object.fromEntries(d.modos_analisis.map(p=>[p.modo,p]));
    $('#modo-estado').textContent='';
  }catch(e){
    $('#modo-estado').textContent='No pude actualizar los modos disponibles. El servidor comprobará el modo al enviar la foto.';
  }
  const general=$('#modo-general');
  const seleccionado=general.value||MODO_DEMO;
  general.innerHTML=opcionesModos(seleccionado);general.value=seleccionado;
  document.querySelectorAll('select[data-modo]').forEach(el=>{
    const valor=el.value;el.innerHTML=opcionesModos(valor);el.value=valor;
  });
  if(modoBloqueado(general.value))
    $('#modo-estado').textContent='El modo elegido no está disponible. Elegí otro o revisá la configuración del servidor.';
  return perfilesModos;
}
actualizarModos();
window.addEventListener('focus',actualizarModos);
$('#modo-general').onchange=()=>{
  const v=$('#modo-general').value;
  $('#modo-estado').textContent=modoBloqueado(v)?'El modo elegido no está disponible.':'';
  for(const it of items){if(!it.modoFijo&&it.estado==='espera'){it.modo=v;pintar(it);}}
};

const SNIP={
 curl:`# una foto, esperando el resultado en la conexión (25-60 s)
curl -s -F "file=@foto.jpg" -F "modo=alto" -F "contexto=vidrios rotos en la vereda" ${RUTAS.clasificar}

# lote: encolar (respuesta inmediata con id)...
curl -s -F "file=@foto.jpg" -F "modo=alto" -F "contexto=hay ratas" ${T}
# ...consultar hasta que esté listo o dé error...
curl -s "${T}?id=ID"
# ...y cancelar una que siga en cola
curl -s -X POST "${O}/trabajos/cancelar${SUF}?id=ID"`,
 python:`import time, requests

TRABAJOS = "${T}"
with open("foto.jpg", "rb") as f:
    t = requests.post(TRABAJOS, files={"file": f},
                      data={"modo": "alto", "contexto": "vidrios rotos en la vereda"}).json()
while t["estado"] not in ("listo", "error"):
    time.sleep(4)
    t = requests.get(TRABAJOS, params={"id": t["trabajo"]}).json()
print(t.get("resultado") or t)`,
 js:`const fd = new FormData();
fd.append("file", fileInput.files[0]);
fd.append("modo", "alto"); // bajo, medio, alto o prueba
fd.append("contexto", "vidrios rotos en la vereda"); // opcional, por foto
let t = await (await fetch("${T}", { method: "POST", body: fd })).json();
while (t.estado !== "listo" && t.estado !== "error") {
  await new Promise(r => setTimeout(r, 4000));
  t = await (await fetch("${T}?id=" + t.trabajo)).json();
}
console.log(t.resultado || t.detail);`
};
['curl','python','js'].forEach(l=>$('#code-'+l).textContent=SNIP[l]);
$('#tabs').onclick=e=>{const b=e.target.closest('.tab');if(!b)return;
  document.querySelectorAll('.tab').forEach(t=>t.classList.toggle('active',t===b));
  document.querySelectorAll('.code').forEach(c=>c.classList.remove('active'));
  $('#code-'+b.dataset.l).classList.add('active');};
$('#copiasnip').onclick=()=>{
  const activa=document.querySelector('.tab.active');
  navigator.clipboard.writeText(SNIP[activa.dataset.l]).then(()=>{
    $('#copiasnip').textContent='Copiado';
    setTimeout(()=>$('#copiasnip').textContent='Copiar',1400);
  });
};
fetch(O+'/salud'+SUF).then(r=>r.json()).then(h=>{
  // en la operación normal no hay nada para anunciar; solo se avisa si la
  // verificación cruzada está caída (los resultados saldrían degradados)
  if(!h.verificacion){
    const a=$('#aviso');
    a.textContent='La verificación cruzada está suspendida: los análisis no van a dar resultados confiables.';
    a.style.display='block';
  }}).catch(()=>{});

// ---- lote de fotos ----------------------------------------------------------
// Cada foto es una tarjeta con una banda de estado que cuenta su vida entera:
// en espera -> enviando -> en cola (con puesto y espera estimada) ->
// analizando (con cronómetro) -> listo (con duración y gravedad) o error.
// El navegador manda de a MAX_VUELO trabajos (el servidor procesa de a uno y
// tiene tope por IP) y consulta el estado de todos en una pasada cada POLL_MS.
const MAX_VUELO=3,POLL_MS=3500,REINTENTOS_ENVIO=60,SEG_POR_FOTO=45;
let items=[],iniciado=false,pollTimer=null,seq=0,sondeando=false;

const drop=$('#drop'),file=$('#file');
drop.onclick=()=>file.click();
drop.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();file.click();}});
['dragover','dragenter'].forEach(e=>document.addEventListener(e,ev=>{ev.preventDefault();drop.classList.add('over')}));
['dragleave','drop'].forEach(e=>document.addEventListener(e,ev=>{ev.preventDefault();drop.classList.remove('over')}));
document.addEventListener('drop',ev=>{if(ev.dataTransfer.files.length)agregar(ev.dataTransfer.files)});
file.addEventListener('change',()=>{if(file.files.length){agregar(file.files);file.value='';}});
window.addEventListener('beforeunload',e=>{
  const pendientes=items.some(i=>['enviando','en_cola','procesando'].includes(i.estado))
    ||(iniciado&&items.some(i=>i.estado==='espera'));
  if(pendientes){e.preventDefault();e.returnValue='';}
});

function agregar(lista,modoElegido=null,contextoInicial=''){
  let rechazadas=0;
  for(const f of lista){
    if(!f.type.startsWith('image/')){rechazadas++;continue;}
    const it={n:++seq,file:f,estado:'espera',trabajo:null,resultado:null,detalle:'',
              posicion:null,reenvios:0,reenvios404:0,card:null,nota:'',noAntes:null,ctx:'',armada:false,
              tProc:null,tFin:null,dur:null,modo:modoElegido||$('#modo-general').value||MODO_DEMO,modoFijo:null};
    it.ctx=contextoInicial;
    items.push(it);crearTarjeta(it);pintar(it);
  }
  const err=$('#err');
  if(rechazadas){err.textContent=rechazadas+(rechazadas===1?' archivo no es una imagen y se ignoró.':' archivos no son imágenes y se ignoraron.');err.style.display='block';}
  else err.style.display='none';
  actualizarBarra();
  if(iniciado)bombear();
}

function crearTarjeta(it){
  const el=document.createElement('div');el.className='tar';
  const mini=document.createElement('div');mini.className='miniatura';
  const img=document.createElement('img');
  img.alt=it.file.name;img.src=URL.createObjectURL(it.file);
  img.style.cursor='zoom-in';img.title='Ver la foto completa';
  img.onclick=()=>window.open(img.src,'_blank');
  img.tabIndex=0;img.setAttribute('role','button');
  img.setAttribute('aria-label','Ver la foto completa: '+it.file.name);
  img.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();img.click();}};
  mini.appendChild(img);
  const banda=document.createElement('div');banda.className='banda';
  const cuerpo=document.createElement('div');cuerpo.className='tarbody';
  cuerpo.innerHTML=`<div class="tarnombre" title="${esc(it.file.name)}">${esc(it.file.name)}</div><div class="tarres"></div>`;
  const ctxi=document.createElement('input');
  ctxi.className='ctxfoto';ctxi.type='text';
  ctxi.placeholder='Contá lo que no se ve (opcional)';
  ctxi.setAttribute('aria-label','Contexto de '+it.file.name+' (hasta 2000 caracteres)');
  ctxi.value=it.ctx;
  ctxi.oninput=()=>{
    const limite=contextoLimitado(ctxi.value);
    if(limite!==ctxi.value.trim())ctxi.value=limite;
    it.ctx=ctxi.value;
  };
  const modo=document.createElement('label');modo.className='modofoto';
  modo.innerHTML=`Modo de esta foto <select data-modo aria-label="Modo de análisis de ${esc(it.file.name)}">${opcionesModos(it.modo)}</select><span class="modo-nota"></span>`;
  modo.querySelector('select').onchange=e=>{if(!it.modoFijo&&it.estado==='espera'){it.modo=e.target.value;pintar(it);}};
  cuerpo.insertBefore(modo,cuerpo.querySelector('.tarres'));
  cuerpo.insertBefore(ctxi,cuerpo.querySelector('.tarres'));
  el.appendChild(mini);el.appendChild(banda);el.appendChild(cuerpo);
  it.card=el;$('#tarjetas').appendChild(el);
}

function enVuelo(){return items.filter(i=>['enviando','en_cola','procesando'].includes(i.estado)).length}

function bombear(){
  if(!iniciado)return;
  // una sola subida a la vez: si hubiera varias en paralelo, la foto más
  // liviana llegaría primero y el servidor procesaría fuera de orden; el
  // que termina de subir vuelve a llamar a bombear() para la siguiente
  if(!items.some(i=>i.estado==='enviando')){
    for(const it of items){
      if(enVuelo()>=MAX_VUELO)break;
      if(it.estado==='espera'&&it.armada&&(!it.noAntes||Date.now()>=it.noAntes)){
        enviar(it);
        break;
      }
    }
  }
  actualizarBarra();
}

async function enviar(it){
  it.modoFijo=it.modoFijo||it.modo;
  it.ctx=contextoLimitado(it.ctx);
  const enPrueba=it.modoFijo==='prueba';
  it.estado='enviando';it.nota='';pintar(it);
  await actualizarModos();
  if(modoBloqueado(it.modoFijo)){
    fallar(it,'El modo elegido no está disponible. No se cambió a otro modo.');bombear();return;
  }
  const fd=new FormData();fd.append('file',it.file);fd.append('modo',it.modoFijo);
  if(it.ctx)fd.append('contexto',it.ctx);
  try{
    // techo de subida: con la bomba serializada, una subida colgada
    // frenaría el lote entero; pasado el techo la tarjeta falla (con
    // Reintentar) y la bomba sigue con la siguiente
    const corte=new AbortController();
    const corteT=setTimeout(()=>corte.abort(),120000);
    let r;
    try{
      r=await fetch(T,{method:'POST',body:fd,signal:corte.signal});
    }finally{
      clearTimeout(corteT);
    }
    const detalle503=r.status===503?(await r.json().catch(()=>null))?.detail:null;
    if(typeof detalle503==='string'&&detalle503.startsWith('El modo elegido')){
      await actualizarModos();fallar(it,detalle503);bombear();return;
    }
    // En prueba sólo se reintenta cuando la cola rechazó la carga antes de admitirla.
    const rechazoDeCola=r.status===503&&(!enPrueba||[
      'el servidor está degradado; reintentá más tarde',
      'no hay lugar en la cola de trabajos; reintentá en un rato',
    ].includes(detalle503));
    if(r.status===429||rechazoDeCola){
      const ra=parseInt(r.headers.get('Retry-After'),10);
      const pausa=(isNaN(ra)||ra<1?15:Math.max(5,ra))*1000;
      it.reenvios++;
      if(it.reenvios>REINTENTOS_ENVIO){fallar(it,'el servidor estuvo ocupado demasiado tiempo; reintentá a mano');return;}
      it.estado='espera';it.nota='servidor lleno, reintenta solo';it.noAntes=Date.now()+pausa;pintar(it);
      setTimeout(bombear,pausa+80);
      return;
    }
    if(!r.ok){
      const detalle=r.status===503?detalle503:(await r.json().catch(()=>null))?.detail;
      fallar(it,detalle||('no se pudo enviar (HTTP '+r.status+')'),
        enPrueba&&(r.status>=500||r.status===408));
      return;
    }
    const d=await r.json();
    if(d.estado==='listo'&&d.resultado){it.tProc=it.tProc||Date.now();resolver(it,d.resultado);return;}
    if(enPrueba){
      if(r.status!==202||typeof d.trabajo!=='string'||!d.trabajo){
        fallar(it,'El servidor no confirmó el envío.',true);return;
      }
      if(d.consumo_api)it.trabajoAceptado=d;
    }
    it.trabajo=d.trabajo;it.posicion=d.posicion;it.estado='en_cola';pintar(it);
    bombear();
  }catch(e){
    fallar(it,e.name==='AbortError'?'la subida tardó demasiado':'no se pudo enviar: '+e.message,enPrueba);
  }
  actualizarBarra();
}

function arrancarPoll(){
  if(pollTimer)return;
  pollTimer=setInterval(sondear,POLL_MS);
  setTimeout(sondear,900);
  setInterval(tic,1000);
}

async function sondear(){
  if(sondeando)return;
  sondeando=true;
  try{
    for(const it of items){
      if(!it.trabajo||!['en_cola','procesando'].includes(it.estado))continue;
      try{
        const r=await fetch(T+'?id='+encodeURIComponent(it.trabajo));
        if(r.status===404){
          if(it.modoFijo==='prueba'){
            fallar(it,'El trabajo ya no está disponible.',true);
            continue;
          }
          // el servidor se reinició y perdió el registro: se reenvía una vez
          it.trabajo=null;
          if(it.reenvios404){fallar(it,'el trabajo se perdió; reintentá a mano');}
          else{it.reenvios404=1;it.estado='espera';it.nota='el servidor se reinició, se reenvía';pintar(it);bombear();}
          continue;
        }
        if(!r.ok)continue;
        const d=await r.json();
        if(d.estado==='listo')resolver(it,d.resultado);
        else if(d.estado==='error')fallar(it,d.detail||'falla en el análisis',it.modoFijo==='prueba');
        else if(d.estado==='cancelado')fallar(it,'el trabajo fue cancelado');
        else{
          const cambio=it.estado!==d.estado||it.posicion!==d.posicion;
          if(d.estado==='procesando'&&!it.tProc)it.tProc=Date.now();
          it.estado=d.estado;it.posicion=d.posicion;
          if(cambio)pintar(it);
        }
      }catch(e){/* corte de red transitorio: la próxima pasada lo cubre */}
    }
  }finally{sondeando=false;}
}

async function quitar(it){
  // Encolada en el servidor: se cancela allá primero. Un 409 significa que
  // el análisis arrancó en el medio: la foto ya no se puede quitar.
  if(it.estado==='en_cola'&&it.trabajo){
    try{
      const r=await fetch(O+'/trabajos/cancelar'+SUF+'?id='+encodeURIComponent(it.trabajo),{method:'POST'});
      if(r.status===409){
        it.estado='procesando';if(!it.tProc)it.tProc=Date.now();pintar(it);
        return;
      }
    }catch(e){/* si el servidor no contesta, igual se quita de la página */}
  }else if(!['espera','en_cola'].includes(it.estado)){
    return;
  }
  const img=it.card.querySelector('img');
  if(img&&img.src.startsWith('blob:'))URL.revokeObjectURL(img.src);
  it.card.remove();
  items=items.filter(x=>x!==it);
  if(!items.length)iniciado=false;
  actualizarBarra();
  bombear();
}

function resolver(it,resultado){
  it.tFin=Date.now();
  if(it.tProc)it.dur=Math.max(1,Math.round((it.tFin-it.tProc)/1000));
  it.consumoPendiente=it.modoFijo==='prueba'&&resultado.costo_api_completo===false;
  it.estado='listo';it.resultado=resultado;pintar(it);bombear();
}

function fallar(it,motivo,consumoPendiente=false){
  it.tFin=Date.now();
  it.estado='error';it.detalle=motivo||'falla';it.consumoPendiente=consumoPendiente;
  pintar(it);bombear();
}

const puedeReintentar=it=>it.estado==='error'&&!it.consumoPendiente;

// cronómetro y espera estimada, refrescados por segundo sin repintar la tarjeta
function tic(){
  for(const it of items){
    const der=it.card.querySelector('.banda .der');
    if(!der)continue;
    if(it.estado==='procesando'&&it.tProc)
      der.textContent=Math.round((Date.now()-it.tProc)/1000)+' s';
    else if(it.estado==='en_cola'&&it.posicion)
      der.textContent='espera aprox. '+etaTexto(it.posicion);
  }
}

function etaTexto(puesto){
  const s=puesto*SEG_POR_FOTO;
  return s<90?('~'+s+' s'):('~'+Math.round(s/60)+' min');
}

function pintar(it){
  const selectorModo=it.card.querySelector('.modofoto select');
  selectorModo.value=it.modoFijo||it.modo;selectorModo.disabled=!!it.modoFijo||it.estado!=='espera';
  it.card.querySelector('.modo-nota').textContent=modoBloqueado(selectorModo.value)?'No disponible':'';
  const banda=it.card.querySelector('.banda');
  const mini=it.card.querySelector('.miniatura');
  const res=it.card.querySelector('.tarres');
  mini.querySelectorAll('.puesto,.velo,.quitarbtn').forEach(x=>x.remove());
  it.card.classList.toggle('activa',it.estado==='procesando');
  it.card.classList.toggle('fallida',it.estado==='error');
  it.card.classList.toggle('apagada',it.estado==='espera'||it.estado==='en_cola'||it.estado==='enviando');
  banda.className='banda';
  if(it.estado==='espera'||it.estado==='en_cola'){
    const q=document.createElement('button');
    q.className='quitarbtn';q.textContent='\u2715';
    q.title='Quitar esta foto';q.setAttribute('aria-label','Quitar '+it.file.name);
    q.onclick=()=>quitar(it);
    mini.appendChild(q);
  }
  if(it.estado==='espera'){
    banda.innerHTML='Por enviar'+(it.nota?`<span class="der">${esc(it.nota)}</span>`:'<span class="der">todavía en tu navegador</span>');
  }else if(it.estado==='enviando'){
    banda.innerHTML='<span class="spinmini spinoscuro"></span>Enviando<span class="der"></span>';
  }else if(it.estado==='en_cola'){
    banda.innerHTML=`En cola · puesto ${esc(it.posicion||'?')}<span class="der">espera aprox. ${esc(etaTexto(it.posicion||1))}</span>`;
    if(it.posicion){
      const p=document.createElement('div');p.className='puesto';p.textContent=it.posicion+'º';
      mini.appendChild(p);
    }
  }else if(it.estado==='procesando'){
    banda.className='banda proc';
    const seg=it.tProc?Math.round((Date.now()-it.tProc)/1000):0;
    banda.innerHTML='<span class="spinmini"></span>Analizando<span class="der">'+seg+' s</span>';
    const v=document.createElement('div');v.className='velo';v.innerHTML='<div class="spin"></div>';
    mini.appendChild(v);
  }else if(it.estado==='listo'){
    banda.className=it.consumoPendiente?'banda':'banda ok';
    banda.innerHTML=`${it.consumoPendiente?'Consumo pendiente':'Análisis terminado'}<span class="der">${esc(it.dur?it.dur+' s':'')}</span>`;
  }else{
    banda.className='banda mal';
    banda.innerHTML='Error<span class="der"></span>';
  }
  const ctxi=it.card.querySelector('.ctxfoto');
  if(ctxi){
    const eco=it.card.querySelector('.ctxeco');
    if(it.estado==='espera'){
      ctxi.style.display='';
      if(eco)eco.remove();
    }else{
      ctxi.style.display='none';
      if((it.ctx||'').trim()&&!eco){
        const e=document.createElement('div');
        e.className='ctxeco';
        e.innerHTML='<b>Contexto:</b> '+esc(it.ctx.trim());
        ctxi.after(e);
      }
    }
  }
  if(it.estado==='error'){
    res.innerHTML=`<div class="tardesc">${esc(it.detalle)}</div>`+
      (it.consumoPendiente
        ? '<div class="tardesc">Consumo pendiente. Descargá el JSON para conciliarlo antes de volver a analizar.</div>'
        : '<button class="btn retrybtn" style="align-self:flex-start">Reintentar</button>');
    if(puedeReintentar(it))res.querySelector('.retrybtn').onclick=()=>{
      reintentar(it);iniciado=true;bombear();arrancarPoll();};
  }else if(it.estado==='listo'){
    res.innerHTML=renderResultado(it.resultado);
    if(it.consumoPendiente){
      res.insertAdjacentHTML('beforeend','<div class="tardesc">Descargá el JSON para conciliar el consumo antes de volver a analizar.</div>');
    }else{
      const nuevo=document.createElement('div');nuevo.className='reanalisar';
      nuevo.innerHTML=`<label>Modo del nuevo análisis <select data-modo>${opcionesModos(it.modoFijo||it.modo)}</select></label><p>Un nuevo análisis puede volver a consumir la API. El resultado anterior se conserva.</p><button class="btn">Volver a analizar</button>`;
      nuevo.querySelector('button').onclick=()=>{
        const elegido=nuevo.querySelector('select').value;
        if(modoBloqueado(elegido))return;
        agregar([it.file],elegido,it.ctx);items[items.length-1].armada=true;
        iniciado=true;bombear();arrancarPoll();
      };
      res.appendChild(nuevo);
    }
  }else if(res.innerHTML){
    res.innerHTML='';
  }
  actualizarBarra();
}

const fmtNum=n=>Number(n).toLocaleString('es-AR');
function lineaCosto(d){
  // Texto de una línea: importe, tokens (entrada y salida) y costo por millón de tokens.
  if(d.costo_api_completo===false){
    if(!d.costo_api)return 'Costo de procesamiento (API) pendiente de conciliación';
    return 'Costo informado (API): US$ '+d.costo_api.toLocaleString('es-AR',{minimumFractionDigits:4,maximumFractionDigits:4})+' · falta conciliar cargos';
  }
  if(typeof d.costo_api!=='number'||d.costo_api<=0)return '';
  let t='Costo de procesamiento (API): US$ '+d.costo_api.toLocaleString('es-AR',{minimumFractionDigits:4,maximumFractionDigits:4});
  const tok=typeof d.tokens_api==='number'&&d.tokens_api>0?d.tokens_api:null;
  if(tok){
    t+=' · '+fmtNum(tok)+' tokens';
    const desglose=typeof d.tokens_entrada==='number'&&typeof d.tokens_salida==='number';
    if(desglose&&d.tokens_desglose_completo!==false)
      t+=' (entrada '+fmtNum(d.tokens_entrada)+', salida '+fmtNum(d.tokens_salida)+')';
    else if(desglose&&d.tokens_entrada+d.tokens_salida>0)
      t+=' (entrada '+fmtNum(d.tokens_entrada)+', salida '+fmtNum(d.tokens_salida)+', desglose incompleto)';
    t+=' · US$ '+(d.costo_api/tok*1e6).toLocaleString('es-AR',{minimumFractionDigits:2,maximumFractionDigits:2})+' por millón de tokens';
    if(d.tokens_api_completos===false)t+=' · conteo de tokens incompleto';
  }
  return t;
}
// Los detalles de retiro se leen únicamente de problemas confirmados.
function renderProblema(c,revisionEscombros){
  const tipos={heladera:'heladera',lavarropas:'lavarropas',cocina:'cocina',televisor:'televisor',
    electronica:'electrónica',colchon:'colchón',somier:'somier',sillon:'sillón',silla:'silla',mesa:'mesa',
    placard:'placard',estanteria:'estantería',puertas:'puertas',ventanas:'ventanas',maderas:'maderas',
    cajas:'cajas',alfombra:'alfombra',sanitario:'sanitario',vidrios:'vidrios',chatarra:'chatarra',bidones:'bidones',otros:'otros'};
  const cantidad=v=>Number.isInteger(v)&&v>=1&&v<=15?String(v):'sin contar';
  const etiqueta=(mapa,v)=>Object.hasOwn(mapa,v)?mapa[v]:'sin identificar';
  const datos=[];
  if(c.gravedad)datos.push('Gravedad '+c.gravedad+'/5');
  if(c.fuentes)datos.push(c.fuentes+(c.fuentes===1?' fuente':' fuentes'));
  if(c.patente)datos.push('Patente: '+c.patente);
  const campos=[];
  if(c.key==='retiro_escombros'){
    const minimo=revisionEscombros?.bolsas_minimo;
    const completo=revisionEscombros?.bolsas_recuento_completo===true;
    const bolsas=Number.isInteger(minimo)&&(minimo>0||(completo&&minimo===0))
      ?(completo?String(minimo):'al menos '+minimo):cantidad(c.bolsas);
    campos.push('Bolsas: '+bolsas);
    if(!completo&&revisionEscombros?.bolsas_fuentes===1)
      campos.push('Una lectura. Falta corroborar el recuento.');
  }
  if(c.key==='retiro_muebles'){
    const tam=['chico','grande'].includes(c.objeto_tam)?c.objeto_tam:'tamaño sin informar';
    campos.push('Objeto: '+etiqueta(tipos,c.objeto_tipo)+' · '+tam+' · '+cantidad(c.objeto_cant));
    if(Array.isArray(c.objetos)&&c.objetos.length)
      campos.push('Objetos: '+c.objetos.filter(v=>typeof v==='string').slice(0,8).join(', '));
  }
  return `<div class="minicat"><b>${esc(c.nombre||c.key)}</b>`+
    (datos.length?`<span>${esc(datos.join(' · '))}</span>`:'')+
    campos.map(t=>`<div class="campo">${esc(t)}</div>`).join('')+'</div>';
}
function resultadoJSON(d){
  return '<h4 class="mini">JSON</h4><button type="button" class="copyjson" data-copiar>Copiar JSON</button>'+
    '<pre class="json">'+esc(JSON.stringify(d,null,2))+'</pre>';
}
function renderResultado(d){
  const linea=lineaCosto(d);
  const costo=linea?`<div class="tarcosto">${esc(linea)}</div>`:'';
  if(d.evaluacion_foto?.rechazada){
    return `<div class="resultado-cab"><div><div class="etiqueta">Resultado</div><h3 class="tarconcl">Foto rechazada: ${d.evaluacion_foto.ambito==='interior'?'interior':'calidad insuficiente'}</h3></div></div>`+
      `<div class="tardesc">${esc(d.evaluacion_foto.indicacion||'Necesitamos otra foto para evaluar el reclamo.')}</div>`+
      `<div class="modo-nota">Modo: ${esc(nombresModos[d.modo]||d.modo||'Sin informar')} · Análisis: ${esc(d.analisis_estado||'Sin informar')}</div>`+
      `<details class="tardet"><summary>Más detalle</summary><div class="detbody">${resultadoJSON(d)}</div></details>`+
      costo;
  }
  const probs=d.problemas||[];
  const aviso=(d.foto_valida===false&&d.hay_problema)
    ?'La foto no muestra lo que contaste: el reclamo salió de tu texto.':'';
  const revisionMaterial=d.verificacion_escombros?.requiere_revision===true;
  const concl=d.hay_problema
    ?(probs.length===1?'1 incidencia confirmada':probs.length+' incidencias confirmadas')
    :d.hay_reclamo?'Reclamo por texto, sin confirmación en la foto'
    :revisionMaterial?'Requiere revisión del tipo de residuos'
    :d.conclusion?.estado==='preliminar'?'Lectura preliminar: requiere corroboración'
    :d.analisis_estado==='sin_verificacion'||!d.verificacion_activa?'Sin verificación externa'
    :'No se confirmaron problemas';
  const g=d.gravedad_maxima;
  const gravedad=d.hay_problema&&Number.isInteger(g)&&g>=1&&g<=5
    ?`<div class="grav" aria-label="Gravedad ${esc(g)} de 5: ${esc(GRAV[g])}">Gravedad<b>${esc(g)}/5</b>${esc(GRAV[g])}</div>`:'';
  let resumen=`<div class="resultado-cab"><div><div class="etiqueta">Resultado</div><h3 class="tarconcl">${esc(concl)}</h3></div>${gravedad}</div>`;
  const estados=[];
  if(d.analisis_estado==='parcial')estados.push('Análisis parcial');
  if(d.analisis_estado==='sin_verificacion'||!d.verificacion_activa)estados.push('Sin verificación externa');
  if(d.conclusion?.estado==='preliminar')estados.push('Conclusión preliminar');
  if(revisionMaterial)estados.push('Tipo de residuos pendiente de revisión');
  if(estados.length)resumen+='<div class="estados">'+estados.map(t=>`<span class="estado">${esc(t)}</span>`).join('')+'</div>';
  if(aviso)resumen+=`<div class="tardesc">${esc(aviso)}</div>`;
  const revisionBolsas=d.verificacion_escombros;
  if(!probs.some(p=>p.key==='retiro_escombros')&&Number.isInteger(revisionBolsas?.bolsas_minimo)){
    const prefijo=revisionBolsas.bolsas_recuento_completo?'':'al menos ';
    resumen+='<div class="tardesc">Bolsas visibles en la pila: '+prefijo+revisionBolsas.bolsas_minimo+'.</div>';
  }
  if(probs.length)resumen+='<div class="minicats">'+probs.map(c=>renderProblema(c,d.verificacion_escombros)).join('')+'</div>';
  const cc=d.categorias_contexto||[];
  const respaldos=d.modo==='prueba'?{
    compatible:'Pedido por texto, con respaldo en la foto',
    contradice:'Pedido por texto, la foto no coincide',
  }:{};
  if(cc.length)resumen+='<div class="minicats">'+cc.map(c=>{
    const respaldo=Object.hasOwn(respaldos,c.respaldo_visual)
      ?respaldos[c.respaldo_visual]:'Según tu texto, sin confirmar en la foto';
    return `<div class="minicat ctx"><b>${esc(c.nombre||c.key)}</b><span>${esc(respaldo)}</span></div>`;
  }).join('')+'</div>';
  let h='';
  const bolsones=d.observaciones_higiene?.bolsones;
  if(bolsones?.retiro_caba==='excluido_por_presentacion'){
    h+=`<div class="tardesc"><strong>Retiro de escombros: presentación no admitida (CABA).</strong> ${esc(bolsones.indicacion||'Consultá al servicio de recolección cómo gestionar este bolsón.')}</div>`;
  }else if(bolsones?.presente===true){
    h+='<div class="modo-nota">Se observó un bolsón. La admisibilidad de su retiro no se evaluó.</div>';
  }else if(bolsones?.estado==='contradictorio'){
    h+='<div class="modo-nota">La presencia de un bolsón requiere revisión por lecturas contradictorias.</div>';
  }
  const ori=d.observaciones_higiene?.orientacion_limpieza;
  if(ori?.estado==='orientacion_disponible'&&typeof ori.indicacion==='string'&&ori.indicacion.trim()){
    const titulo=ori.tarea==='recoger_deyecciones'
      ?'Orientación: recoger deyecciones'
      :'Orientación: limpieza cotidiana de la vereda';
    h+=`<div class="tardesc"><strong>${esc(titulo)}</strong> ${esc(ori.indicacion)}</div>`;
  }
  const principal=d.problema_principal;
  if(principal?.estado==='seleccionado'&&principal.criterio!=='unico_confirmado'){
    const problema=probs.find(p=>p.key===principal.key);
    if(problema)h+=`<div class="tardesc"><strong>Intervención principal: ${esc(problema.nombre||problema.key)}</strong>. ${esc(principal.motivo||'')}</div>`;
  }else if(principal?.estado==='indeterminado')h+='<div class="modo-nota">La intervención principal requiere revisión.</div>';
  if(d.contexto_visual?.suficiente===false)h+=`<div class="tardesc">${esc(d.contexto_visual.indicacion)}</div>`;
  if(d.estado_evaluacion==='calidad_contradictoria')h+=`<div class="tardesc">${esc(d.evaluacion_foto.indicacion)}</div>`;
  if(d.estado_evaluacion==='senal_negativa_no_corroborada')h+='<div class="tardesc">Hay una observación sobre la ubicación, calidad o encuadre que requiere revisión. La foto no se rechazó automáticamente.</div>';
  if(d.estado_evaluacion==='indeterminada'&&d.evaluacion_foto?.requiere_revision&&d.evaluacion_foto.indicacion)h+=`<div class="tardesc">${esc(d.evaluacion_foto.indicacion)}</div>`;
  if(d.modo)h+=`<div class="modo-nota">Modo de análisis: ${esc(nombresModos[d.modo]||d.modo)}</div>`;
  if(d.analisis_estado==='sin_verificacion')h+='<div class="tardesc">Sin verificación externa. Este resultado no confirma que la foto esté libre de problemas.</div>';
  else if(d.analisis_estado==='parcial')h+='<div class="tardesc">Análisis parcial: no se pudieron completar algunas verificaciones.</div>';
  if((d.analisis_limitaciones||[]).includes('fragmentos_sin_distinguir'))h+='<div class="tardesc">Queda por revisar si los escombros son del cordón o si hay una pila aparte para retirar.</div>';
  if((d.analisis_limitaciones||[]).includes('corroboracion_insuficiente'))h+='<div class="tardesc">Quedan hallazgos pendientes de corroboración.</div>';
  const tiposContenedor={
    contenedor_secos:'reciclables / secos (verde)',
    contenedor_humedos_lateral:'húmedos, carga lateral',
    contenedor_humedos_bilateral:'húmedos, carga bilateral'
  };
  const contenedores=[...new Set((d.elementos_detectados||[])
    .map(e=>e.key).filter(k=>Object.hasOwn(tiposContenedor,k)))];
  if(contenedores.length)h+=`<div class="tarcontenedor">${contenedores.length===1
    ?'Contenedor':'Tipos de contenedor'}: ${esc(contenedores
      .map(k=>tiposContenedor[k]).join('; '))}</div>`;
  if(d.contenedores?.estado==='revision')h+=`<div class="tarcontenedor">Contenedores: requieren revisión. ${esc(d.contenedores.motivo||'')}</div>`;
  if(d.contenedores?.estado==='revision'&&d.contenedores.observaciones_tipos?.length){
    const observados=d.contenedores.observaciones_tipos.map(x=>tiposContenedor[x.key]).filter(Boolean);
    if(observados.length)h+=`<div class="modo-nota">Tipos observados, pendientes de confirmar en el inventario: ${esc(observados.join('; '))}. Esta lista puede estar incompleta.</div>`;
  }
  if(d.contenedores?.estado==='confirmado'&&!d.contenedores.tipos.length)
    h+='<div class="tarcontenedor">No se detectaron contenedores municipales.</div>';
  if(d.descripcion)h+=`<p class="descripcion">${esc(d.descripcion)}</p>`;
  const higiene=d.observaciones_higiene;
  if(higiene&&typeof higiene==='object'&&!Array.isArray(higiene)&&higiene.estado!=='no_aplica'){
    const materiales={hojas:'Hojas',ramas:'Ramas',tierra_polvo:'Tierra o polvo',papel_carton:'Papel o cartón',
      plastico:'Plástico',piedras:'Piedras',hormigon_cascotes:'Hormigón o cascotes',madera:'Madera',
      metal:'Metal',vidrio:'Vidrio',excrementos:'Excrementos',residuos_mezclados:'Residuos mezclados',
      no_identificable:'Material no identificable'};
    const ubicaciones={vereda_frente_inmueble:'vereda frente a un inmueble',otra_vereda:'otra vereda',
      calzada:'calzada',cordon:'cordón',interior:'interior',espacio_publico_especial:'espacio público especial',
      indeterminada:'ubicación indeterminada'};
    const presentaciones={disperso:'disperso',acumulado:'acumulado',bolsa:'en bolsa',bolson:'en bolsón',
      objeto:'objeto',indeterminada:'presentación indeterminada'};
    const cantidades={aislado:'cantidad aislada',significativa:'cantidad significativa',indeterminada:'cantidad indeterminada'};
    const observados=Array.isArray(higiene.materiales)?higiene.materiales.filter(m=>m&&typeof m==='object'&&!Array.isArray(m)):[];
    let detalle=observados.map(m=>{
      const nombre=typeof m.material==='string'&&Object.hasOwn(materiales,m.material)?materiales[m.material]:'Material sin etiqueta conocida';
      const ubicacion=typeof m.ubicacion==='string'&&Object.hasOwn(ubicaciones,m.ubicacion)?ubicaciones[m.ubicacion]:ubicaciones.indeterminada;
      const presentacion=typeof m.presentacion==='string'&&Object.hasOwn(presentaciones,m.presentacion)?presentaciones[m.presentacion]:presentaciones.indeterminada;
      const cantidad=typeof m.cantidad_relativa==='string'&&Object.hasOwn(cantidades,m.cantidad_relativa)?cantidades[m.cantidad_relativa]:cantidades.indeterminada;
      const estado=m.estado==='corroborado'?'Corroborado':m.estado==='pendiente'?'Pendiente de corroboración':'Estado sin informar';
      const fuentes=Number.isInteger(m.fuentes)&&m.fuentes>0?` · ${m.fuentes} ${m.fuentes===1?'fuente':'fuentes'}`:'';
      return `<div class="voto"><b>${esc(nombre)}</b> · ${esc(ubicacion)} · ${esc(presentacion)} · ${esc(cantidad)}<br>${esc(estado+fuentes)}</div>`;
    }).join('');
    if(!observados.length)detalle=`<div class="voto">${Array.isArray(higiene.materiales)&&higiene.materiales.length>0
      ?'El formato de los materiales informados no permite mostrarlos.':higiene.estado==='no_evaluado'
      ?'Los materiales no se evaluaron.':Array.isArray(higiene.materiales)&&['evaluado','parcial'].includes(higiene.estado)
        ?'No se informaron materiales; eso no confirma que no haya residuos.':'No hay una evaluación de materiales disponible.'}</div>`;
    else detalle+='<div class="modo-nota">La lista puede estar incompleta. Las fuentes no indican un porcentaje de certeza. El material por sí solo no determina el servicio de retiro.</div>';
    if(higiene.normalizacion_parcial===true)detalle+='<div class="modo-nota">Algunas ubicaciones no pudieron precisarse. Los materiales se conservan como pendientes de corroboración.</div>';
    const contexto=Array.isArray(higiene.materiales_contexto)?higiene.materiales_contexto.filter(m=>
      m&&typeof m==='object'&&!Array.isArray(m)&&typeof m.material==='string'):[];
    if(contexto.length){
      detalle+='<div class="modo-nota">Información del comentario, no corroborada por la foto:</div>';
      detalle+=contexto.map(m=>{
        const nombre=Object.hasOwn(materiales,m.material)?materiales[m.material]:'Material sin etiqueta conocida';
        const fuentes=Number.isInteger(m.fuentes)&&m.fuentes>0?` · ${m.fuentes} ${m.fuentes===1?'fuente':'fuentes'}`:'';
        return `<div class="voto"><b>${esc(nombre)}</b> · aportado por el texto${esc(fuentes)}</div>`;
      }).join('');
    }
    const lecturas=Array.isArray(higiene.detalle_materiales?.lecturas)?higiene.detalle_materiales.lecturas.filter(l=>
      l&&typeof l==='object'&&!Array.isArray(l)&&typeof l.modelo==='string'&&typeof l.evidencia==='string'&&l.evidencia.trim()):[];
    if(lecturas.length){
      detalle+='<details class="lecturas-materiales"><summary>Qué describió cada modelo</summary>';
      detalle+=lecturas.map(l=>{
        const origen=l.origen==='texto'?' · por el comentario':l.origen==='visual'?' · por la foto':'';
        return `<div class="voto"><b>${esc(typeof l.material==='string'&&Object.hasOwn(materiales,l.material)?materiales[l.material]:'Material sin etiqueta conocida')}</b> · ${esc(l.modelo)}${origen}<br>${esc(l.evidencia)}${l.evidencia_truncada===true?' (texto recortado)':''}${l.normalizacion_parcial===true?'<br>Ubicación pendiente de precisar.':''}</div>`;
      }).join('');
      const hayOrigen=lecturas.some(l=>l.origen==='visual'||l.origen==='texto');
      detalle+=hayOrigen
        ?'<div class="modo-nota">Cada lectura indica si el material se describió en la foto o en el comentario. Un comentario no demuestra el contenido de una bolsa opaca.</div></details>'
        :'<div class="modo-nota">Son lecturas individuales. La identificación de cada foco y la distinción entre foto y comentario siguen pendientes.</div></details>';
    }
    h+=`<details class="tardet materiales"><summary>Materiales informados</summary><div class="detbody">${detalle}</div></details>`;
  }
  const pos=d.posibles||[],pres=d.elementos_detectados||[],duda=d.en_duda||[];
  let det='';
  const descartados=d.descartados_por_foto||[];
  if(descartados.length)det+='<h4 class="mini">Descartados por la foto</h4>'+descartados.map(p=>
    `<div class="voto"><b>${esc(p.nombre||p.key)}</b>${p.motivo?': '+esc(p.motivo):''}</div>`).join('');
  if(pos.length)det+='<h4 class="mini">Posibles (sin confirmar)</h4>'+pos.map(p=>
    `<div class="voto"><b>${esc(String(p.nombre||p.key||'').replace(/_/g,' '))}</b>`+
    `${p.origen==='contexto_vecinal'?' · por tu texto':''}${p.motivo?': '+esc(p.motivo):''}</div>`).join('');
  if(pres.length)det+='<h4 class="mini">Elementos detectados</h4><div class="voto">'+
    pres.map(e=>esc(e.nombre||e.key)).join(', ')+'</div>';
  if(duda.length)det+='<h4 class="mini">Sin consenso</h4><div class="voto">'+
    esc(duda.map(k=>k.replace(/_/g,' ')).join(', '))+'</div>';
  if(d.verificacion_activa&&(d.modelos||[]).length)
    det+='<h4 class="mini">Qué vio cada modelo</h4>'+(d.modelos||[]).map(x=>x.ok
      ?`<div class="voto"><b>${esc(x.modelo)}</b>: ${(x.categorias||[]).length?esc(x.categorias.map(c=>c.key.replace(/_/g,' ')).join(', ')):'sin hallazgos'}${x.descripcion?' · '+esc(x.descripcion):''}</div>`
      :`<div class="voto"><b>${esc(x.modelo)}</b>: no respondió</div>`).join('');
  if(!d.verificacion_activa)det+=`<div class="voto">Sin verificación cruzada (${esc(d.verificacion_motivo||'desactivada')}): no hay resultado confiable.</div>`;
  if((d.modelo_local?.probabilidades||[]).length){
    det+='<h4 class="mini">Modelo local</h4><div class="voto">Puntuaciones del clasificador, no porcentajes de certeza ni incidencias confirmadas.</div>';
    det+=(d.modelo_local.probabilidades||[]).map(p=>`<div class="voto">${esc(p.nombre||p.key)}: ${esc(Number(p.score).toFixed(4))}</div>`).join('');
  }
  det+=resultadoJSON(d);
  // La descripción y los avisos quedan a la vista; el detalle largo (posibles,
  // modelos, materiales, JSON) va plegado.
  h=resumen+h+`<details class="tardet"><summary>Más detalle</summary><div class="detbody">${det}</div></details>`;
  return h+costo;
}

function actualizarBarra(){
  const n=items.length;
  $('#barra').classList.toggle('on',n>0);
  const c=e=>items.filter(i=>i.estado===e).length;
  const listas=c('listo'),errs=c('error'),proc=c('procesando'),
        cola=c('en_cola')+c('enviando'),espera=c('espera');
  const partes=[];
  if(espera)partes.push(`<span class="lej"><span class="pip"></span><b>${espera}</b> por enviar</span>`);
  if(cola)partes.push(`<span class="lej"><span class="pip cola"></span><b>${cola}</b> en cola</span>`);
  if(proc)partes.push(`<span class="lej"><span class="pip proc"></span><b>${proc}</b> analizando</span>`);
  partes.push(`<span class="lej"><span class="pip ok"></span><b>${listas}</b>${n?' de '+n:''} listas</span>`);
  if(errs)partes.push(`<span class="lej"><span class="pip mal"></span><b>${errs}</b> con error</span>`);
  $('#leyenda').innerHTML=partes.join('');
  $('#pfill').style.width=(n?Math.round(100*(listas+errs)/n):0)+'%';
  const ba=$('#analizar');
  ba.textContent=iniciado?'Analizar nuevas':'Analizar '+(n===1?'1 foto':n+' fotos');
  ba.disabled=!items.some(i=>i.estado==='espera'&&!i.armada);
  $('#csvbtn').disabled=!listas;
  $('#jsonbtn').disabled=!listas&&!items.some(i=>i.consumoPendiente);
  $('#limpiar').disabled=!listas&&!items.some(puedeReintentar);
  $('#reerr').style.display=items.filter(puedeReintentar).length>1?'':'none';
}

// delegado: cada tarjeta se vuelve a dibujar al cambiar de estado, asi que
// el listener vive en el contenedor y no en cada boton
$('#tarjetas').addEventListener('click', e=>{
  const b=e.target.closest('[data-copiar]');
  if(!b)return;
  const pre=b.parentElement.querySelector('pre.json');
  if(!pre)return;
  navigator.clipboard.writeText(pre.textContent).then(()=>{
    b.textContent='Copiado';
    setTimeout(()=>{b.textContent='Copiar JSON';},1400);
  }).catch(()=>{b.textContent='No se pudo copiar';});
});

$('#analizar').onclick=()=>{items.forEach(i=>{if(i.estado==='espera')i.armada=true;});iniciado=true;bombear();arrancarPoll();};

function reintentar(it){
  it.estado='espera';it.armada=true;it.detalle='';it.nota='';it.trabajo=null;it.reenvios=0;it.reenvios404=0;
  it.trabajoAceptado=null;it.noAntes=null;it.tProc=null;it.tFin=null;it.dur=null;
  pintar(it);
}

$('#reerr').onclick=()=>{
  items.filter(puedeReintentar).forEach(reintentar);
  iniciado=true;bombear();arrancarPoll();
};

$('#limpiar').onclick=()=>{
  items=items.filter(it=>{
    if(it.estado==='listo'||puedeReintentar(it)){
      const img=it.card.querySelector('img');
      if(img&&img.src.startsWith('blob:'))URL.revokeObjectURL(img.src);
      it.card.remove();
      return false;
    }
    return true;
  });
  if(!items.length)iniciado=false;
  actualizarBarra();
};

$('#jsonbtn').onclick=()=>{
  const datos=items.map(it=>({archivo:it.file.name,contexto:(it.ctx||'').trim(),
    estado:it.estado,modo:it.modoFijo||it.modo,trabajo:it.trabajo,
    resultado:it.resultado,error:it.estado==='error'?it.detalle:null,
    ...(it.consumoPendiente?{consumo_pendiente:true}:{}),
    ...(it.consumoPendiente&&it.trabajoAceptado?{trabajo_aceptado:it.trabajoAceptado}:{})}));
  const blob=new Blob([JSON.stringify(datos,null,2)],{type:'application/json;charset=utf-8'});
  const a=document.createElement('a');a.href=URL.createObjectURL(blob);
  a.download='ojo-urbano-resultados.json';a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),5000);
};

$('#csvbtn').onclick=()=>{
  const cab=['archivo','contexto','estado','hay_problema','gravedad_maxima','predominante','problemas',
    'patente','elementos_detectados','posibles','en_duda','hay_reclamo','foto_valida_estado',
    'verificacion_activa','verificacion_motivo','descripcion','error','trabajo',
    'contenedores_estado','contenedores_motivo','modo','modo_version','analisis_estado','analisis_limitaciones',
    'costo_api','tokens_api','tokens_entrada','tokens_salida','tokens_api_completos','tokens_desglose_completo','conclusion_estado'];
  const filas=[cab];
  for(const it of items){
    const d=it.resultado||{};
    const probs=(d.problemas||[]).map(p=>
      (p.key||'')+(p.gravedad?' (g'+p.gravedad+(p.confianza?', '+p.confianza:'')+')':'')).join(' | ');
    const pat=[...new Set((d.problemas||[]).map(p=>p.patente).filter(Boolean))].join(' | ')||d.patente||'';
    filas.push([it.file.name,(it.ctx||'').trim(),it.estado,d.hay_problema??'',d.gravedad_maxima??'',d.predominante??'',
      probs,pat,(d.elementos_detectados||[]).map(e=>e.key).join(' | '),
      (d.posibles||[]).map(p=>p.key||p.codigo).join(' | '),(d.en_duda||[]).join(' | '),
      d.hay_reclamo??'',d.foto_valida_estado??'',d.verificacion_activa??'',
      d.verificacion_motivo??'',d.descripcion??'',it.estado==='error'?it.detalle:'',it.trabajo||'',
      d.contenedores?.estado??'',d.contenedores?.motivo??'',d.modo||it.modoFijo||it.modo,
      d.modo_version||'',d.analisis_estado||'',(d.analisis_limitaciones||[]).join(' | '),
      d.costo_api??'',d.tokens_api??'',d.tokens_entrada??'',d.tokens_salida??'',d.tokens_api_completos??'',d.tokens_desglose_completo??'',d.conclusion?.estado??'']);
  }
  // comillas para separadores y saltos; el apóstrofo inicial neutraliza
  // fórmulas (=, +, -, @) si el CSV se abre en una planilla
  const celda=v=>{
    let s=String(v??'');
    if(/^\s*[=+@-]/.test(s))s="'"+s;
    if(/[",;\r]/.test(s)||s.includes(String.fromCharCode(10)))s='"'+s.replace(/"/g,'""')+'"';
    return s;
  };
  const txt=String.fromCharCode(0xFEFF)+filas.map(f=>f.map(celda).join(',')).join(String.fromCharCode(13,10));
  const blob=new Blob([txt],{type:'text/csv;charset=utf-8'});
  const a=document.createElement('a');
  a.href=URL.createObjectURL(blob);
  a.download='ojo-urbano-resultados.csv';
  a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),5000);
};
</script></body></html>"""


PERFILES = modos.cargar(verificador, globals())


if __name__ == "__main__":
    estado = "activa" if verificador.disponible() else "desactivada (sin OPENROUTER_API_KEY)"
    print(f"Ojo Urbano -> http://{HOST}:{PORT}  ·  verificación {estado}")
    uvicorn.run(app, host=HOST, port=PORT)
