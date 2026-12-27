#!/usr/bin/env python3
"""Vuelve a clasificar las fotos adjudicadas con el único perfil vigente."""
import os
import sys
from pathlib import Path

# Rutas relativas al repo: el harness se ejecuta desde cualquier clon.
REPO = Path(__file__).resolve().parents[2]
DATOS = REPO / "eval" / "datos"
sys.path.insert(0, str(REPO))
import json, os, sys, time
AQUI=Path(__file__).resolve().parent
OJO=REPO
_env = OJO/".env"      # opcional: solo hace falta para llamar a los modelos
for l in (_env.read_text().splitlines() if _env.exists() else []):
    l=l.strip()
    if l and not l.startswith("#") and "=" in l:
        k,_,v=l.partition("="); os.environ.setdefault(k.strip(),v.strip())
import servidor
if not servidor.salud()["verificacion"]:
    sys.exit("Configurá OPENROUTER_API_KEY y VERIFICADORES_PRUEBA.")
SAL=REPO/"eval"/"vision"/"private"/"recaptura-prueba.jsonl"
SAL.parent.mkdir(parents=True, exist_ok=True)
adj={x["n"]:x for x in json.load(open(DATOS/"adjudicacion.json"))}
mues={x["n"]:x for x in json.load(open(DATOS/"muestra.json"))}
hechas=set()
if SAL.exists():
    for l in SAL.read_text().splitlines():
        try: hechas.add(json.loads(l)["n"])
        except Exception: pass
pend=[n for n,a in sorted(adj.items()) if not a.get("basura") and n not in hechas]
pend=pend[:int(os.environ.get("TOPE","30"))]
print(f"pendientes esta vuelta: {len(pend)} (hechas {len(hechas)})")
faltan=[]
t0=time.time()
with SAL.open("a") as f:
    for i,n in enumerate(pend,1):
        # muestra.json NO trae rutas ni URLs (privacidad). Las fotos salen
        # del cache que arma el operador desde su base privada.
        cache=DATOS.parent/"fotos_cache"; cache.mkdir(exist_ok=True)
        ruta=cache/(mues[n]["ident"].replace("/","-")+".jpg")
        if not ruta.exists():
            # sin URLs versionadas a proposito: las fotos son de vecinos.
            # El operador arma el cache desde su base privada.
            faltan.append(mues[n]["ident"]); continue
        resultado = servidor._publica(servidor.procesar(ruta.read_bytes(), "", "1"))
        f.write(json.dumps({"n": n, "ident": mues[n]["ident"], "resultado": resultado},
                           ensure_ascii=False) + "\n")
        f.flush()
        if i%10==0: print(f"  {i}/{len(pend)} ({(time.time()-t0)/i:.0f}s/foto)")
if faltan:
    print(f"!! faltaban {len(faltan)} fotos en eval/fotos_cache/ y se saltearon.")
    print("   Ver eval/README.md: hay que armar el cache desde la base privada.")
print("ok")
