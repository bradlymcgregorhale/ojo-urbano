"""Reconoce un cuerpo verde con un cabezal regional sobre el DINOv2 ya cargado."""
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image


@lru_cache(maxsize=1)
def _pesos():
    with np.load(Path(__file__).with_name('reciclables_regional.npz'), allow_pickle=False) as archivo:
        return archivo['coef'].ravel(), archivo['intercept'].item()


def _cuerpo_verde(puntajes, rgb):
    # El mismo grupo de cuatro parches debe identificar el cuerpo y aportar el color.
    bloques = (puntajes[:-1, :-1] + puntajes[1:, :-1] + puntajes[:-1, 1:] + puntajes[1:, 1:]) / 4
    fila, columna = np.unravel_index(bloques.argmax(), bloques.shape)
    if bloques[fila, columna] < 4.32:
        return False
    zona = rgb[14 * fila:14 * (fila + 2), 14 * columna:14 * (columna + 2)]
    tono, saturacion, brillo = np.asarray(Image.fromarray(zona).convert('HSV')).transpose(2, 0, 1)
    verde = (tono >= 48) & (tono <= 146) & (saturacion >= 44) & (brillo >= 22)
    return bool(verde.mean() >= .70)


def corroborar(img, modelo):
    if modelo is None:
        return False
    import torch

    mayor = max(img.size)
    ancho, alto = (max(3, round(32 * lado / mayor)) for lado in img.size)
    rgb = np.asarray(img.convert('RGB').resize((14 * ancho, 14 * alto), Image.Resampling.BICUBIC))
    pixeles = rgb.astype(np.float32) / 255
    pixeles -= np.float32([.485, .456, .406])
    pixeles /= np.float32([.229, .224, .225])
    with torch.inference_mode():
        tensor = torch.from_numpy(pixeles).permute(2, 0, 1).unsqueeze(0).to(modelo.device)
        parches = modelo(pixel_values=tensor).last_hidden_state[0, 1:].float()
        parches = torch.nn.functional.normalize(parches, dim=1).cpu().numpy()
    coef, sesgo = _pesos()
    puntajes = (parches @ coef + sesgo).reshape(alto, ancho)
    return _cuerpo_verde(puntajes, rgb)
