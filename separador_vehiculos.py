"""Contorno de cada vehículo de una foto, en CPU (Mask R-CNN de torchvision).

Dos motos juntas se superponen: un rectángulo que encierra una también tapa la
otra. Por eso hace falta la silueta y no sólo la caja. Los pesos (BSD, COCO) se
descargan una vez a TORCH_HOME. El modelo ocupa unos 500 MB mientras trabaja,
así que se carga por pedido y se suelta al terminar.
"""
import ctypes
import gc
import threading

CLASES = {"car", "motorcycle", "truck", "bus", "bicycle"}
CONFIANZA = 0.4
# Dos detecciones que comparten esta parte de la menor son el mismo vehículo
# visto dos veces (el asiento de una moto detectado como otra moto).
MISMO_OBJETO = 0.6
_lock = threading.Lock()


def disponible():
    try:
        import torchvision.models.detection  # noqa: F401
    except ImportError:
        return False
    return True


def _soltar_memoria():
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


def unir_repetidas(detecciones):
    """Junta las detecciones que pisan la misma silueta. Queda la más confiable."""
    salida = []
    for det in sorted(detecciones, key=lambda d: -d["confianza"]):
        area = int(det["mascara"].sum())
        for previa in salida:
            comun = int((det["mascara"] & previa["mascara"]).sum())
            if comun and comun / max(1, min(area, int(previa["mascara"].sum()))) >= MISMO_OBJETO:
                previa["mascara"] = previa["mascara"] | det["mascara"]
                a, b = previa["caja"], det["caja"]
                previa["caja"] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                break
        else:
            if area:
                salida.append(dict(det))
    return salida


def separar(imgs):
    """Por foto: [{caja, clase, confianza, mascara (bool alto x ancho)}]."""
    import torch
    from torchvision.models.detection import MaskRCNN_ResNet50_FPN_V2_Weights, maskrcnn_resnet50_fpn_v2
    pesos = MaskRCNN_ResNet50_FPN_V2_Weights.COCO_V1
    nombres, preparar = pesos.meta["categories"], pesos.transforms()
    with _lock:
        modelo = maskrcnn_resnet50_fpn_v2(weights=pesos, box_score_thresh=CONFIANZA,
                                          min_size=640, max_size=1066).eval()
        try:
            fotos = []
            for img in imgs:
                with torch.inference_mode():
                    r = modelo([preparar(img)])[0]
                fotos.append(unir_repetidas([
                    {"caja": [int(v) for v in caja], "clase": nombres[int(etiqueta)],
                     "confianza": round(float(puntaje), 3), "mascara": (mascara[0] > .5).numpy()}
                    for caja, etiqueta, puntaje, mascara in zip(r["boxes"], r["labels"], r["scores"], r["masks"])
                    if nombres[int(etiqueta)] in CLASES]))
            return fotos
        finally:
            del modelo
            _soltar_memoria()
