"""Bind the fixed receiver adapter to the actual grouped-core defaults.

These receiver/system flows do not override the core's geometry. Therefore the
captured literal defaults and the actual adapter instantiation are part of proof.
"""
from pathlib import Path
import hashlib
import re
from cf2_shared_config import ARCHITECTURE, SPATIAL_LANES, DEFAULT_ENGINE_PE,ENGINE_OWNERS, selected_rtl, require_engine_binding, require_grouped_sources

DEFAULT_BANKS=[64 if i%2==0 else 4 for i in range(15)]

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def clean(path):
    text=Path(path).read_text(encoding="utf-8-sig")
    return re.sub(r"//[^\n]*|/\*[\s\S]*?\*/", "", text)

def identity():
    return dict(architecture=ARCHITECTURE,spatial_lanes=SPATIAL_LANES,
                banks_per_lane=True,engine_pe=list(DEFAULT_ENGINE_PE),engine_owners=ENGINE_OWNERS,banks=list(DEFAULT_BANKS))

def validate_receiver_core_defaults(cf,adapter):
    cf,adapter=Path(cf).resolve(),Path(adapter).resolve()
    selected_rtl(cf)
    try:require_grouped_sources(cf)
    except RuntimeError as exc:raise ValueError(str(exc)) from exc
    paths=[cf/"rtl/ce_cf_stream.sv",cf/"rtl/ce_cf_accelerator.sv"]
    for path in paths:
        text=clean(path)
        lanes=re.findall(r"parameter\s+integer\s+SPATIAL_LANES\s*=\s*(\d+)",text)
        engines=re.findall(r"parameter\s+integer\s+ENGINE_PE\s*\[\s*0\s*:\s*1\s*\]\s*=\s*'\{([^}]+)\}",text)
        if lanes!=["2"] or len(engines)!=1 or [int(x) for x in engines[0].split(",")]!=list(DEFAULT_ENGINE_PE):
            raise ValueError("Receiver requires explicit grouped-core defaults 2 lanes / 64,64: "+str(path))
    stream=clean(paths[0])
    forwarded=re.findall(r"ce_cf_accelerator\s*#\s*\(([\s\S]*?)\)\s*u_accelerator\s*\(",stream)
    if len(forwarded)!=1:
        raise ValueError("Expected one named ce_cf_accelerator instance in stream")
    actual={a:b for a,b in re.findall(r"\.([A-Z_]+)\s*\(\s*([A-Z_]+)\s*\)",forwarded[0])}
    if actual!={"BANKS":"BANKS","SPATIAL_LANES":"SPATIAL_LANES","ENGINE_PE":"ENGINE_PE"}:
        raise ValueError("Stream does not forward the exact geometry to its core")
    text=clean(adapter)
    instances=re.findall(r"ce_cf_stream\s*#\s*\(([\s\S]*?)\)\s*u_stream\s*\(",text)
    if len(instances)!=2 or any(re.sub(r"\s+","",v)!=".BANKS(BANKS)" for v in instances):
        raise ValueError("Receiver adapter unexpectedly overrides grouped-core geometry")
    banks=re.findall(r"parameter\s+integer\s+BANKS\s*\[\s*0\s*:\s*14\s*\]\s*=\s*'\{([^}]+)\}",text)
    if len(banks)!=1 or [int(x) for x in banks[0].split(",")]!=DEFAULT_BANKS:
        raise ValueError("Receiver adapter BANKS default does not match its declared configuration")
    return {"status":"PASS_FIXED_RECEIVER_CORE_DEFAULTS",**identity(),
            "sources":{str(p):sha(p) for p in paths+[adapter]}}

def require_receiver_identity(record,label="receiver result"):
    require_engine_binding(record,DEFAULT_ENGINE_PE)
    if record.get("banks")!=DEFAULT_BANKS:
        raise ValueError(label+" has a different receiver bank configuration")
    return record
