"""Independent integer Python CE reference, from raw LTF samples to final H.

No C++, torch or RTL execution is used. Parameters are the six exported MEMs.
Python arbitrary precision integers implement exact reductions and square roots;
the fixed-point format boundaries explicitly round, wrap or saturate.
"""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from check_integer_maps import block, load_parameters, read_mem, read_maps, signed

TONE_MASK = int('1111111111111111111111111100000000000111111111111111111111111110',2)
LTS_NEG = int('0000101001100000010100110000000000000000010101100111110101001100',2)


def sat(value, width):
    return min((1 << (width-1))-1,max(-(1 << (width-1)),value))


def rnd(value, shift):
    return (value+(1 << (shift-1))) >> shift


def round_even(value, shift):
    quotient, remainder = divmod(value,1 << shift)
    half = 1 << (shift-1)
    return quotient + (remainder>half or (remainder==half and quotient&1))


def parameters(directory):
    result=load_parameters(directory)
    result['bnn_fp_layers.mem']=read_mem(directory/'bnn_fp_layers.mem',2008,16)
    result['bnn_snr.mem']=read_mem(directory/'bnn_snr.mem',128,60)
    if result['bnn_snr.mem'][67] != (48<<16 | 40<<8 | 42):
        raise ValueError('Unsupported SNR ROM format')
    return result


def snr_gate(h, rom):
    p=sum(a*a+b*b+c*c+d*d for a,b,c,d in h)
    cr=sum(a*c+b*d for a,b,c,d in h)
    ci=sum(b*c-a*d for a,b,c,d in h)
    x=p+2*cr
    k=55-max(0,p.bit_length()-1)
    q=cr*cr+ci*ci
    root=math.isqrt(q << (2*k))
    va,vb=2*root,(p << k)-2*root
    ea,eb=max(0,va.bit_length()-1),max(0,vb.bit_length()-1)
    xa,xb=(va << (55-ea)) >> 7,(vb << (55-eb)) >> 7
    acc=(ea-eb)*signed(rom[0],60)
    for i in range(1,41):
        ta,tb=xa+(xa>>i),xb+(xb>>i)
        da,db=ta<(1<<49),tb<(1<<49)
        if da:xa=ta
        if db:xb=tb
        acc+=(int(db)-int(da))*signed(rom[i],60)
    snr=-(30<<48) if va==0 else (60<<48) if vb==0 else min(60<<48,max(-(30<<48),acc))
    snr_q4=signed(rnd(snr,44),16)
    floor4sqrt=math.isqrt(q*16)
    raw_noise=p-((floor4sqrt+1)>>1)
    noise=max(min(raw_noise,(1<<32)-1),int(x>104000000000)+int(x>=312000000000))
    difference=signed(rom[64],60)-snr
    magnitude=abs(difference)
    c=rom[65]
    if c<=0:raise ValueError('Gate scale must be positive')
    saturated=magnitude>=c*16
    n=0
    for j in (3,2,1,0):
        if magnitude>=c*(1<<j):
            magnitude-=c*(1<<j);n|=1<<j
    remaining=c-magnitude
    exponential=1<<48
    for i in range(1,43):
        term=signed(rom[72+i],60)
        if remaining>=term:
            remaining-=term;exponential+=exponential>>i
    denominator=(1<<48)+(0 if saturated else exponential>>(n+1))
    quotient=(1<<64)//denominator
    gate=(quotient+1)>>1
    if difference>0:gate=32768-gate
    return {'noise':noise,'snr_q4':snr_q4,'g_q15':gate,'xsum':x}


def infer(raw, params):
    if len(raw)!=64 or any(len(row)!=4 for row in raw):raise ValueError('Expected 64 bins x four signed input components')
    if any(not -32768<=int(v)<=32767 for row in raw for v in row):raise ValueError('Input must fit signed 16 bits')
    h=[[int(v)*(-1 if (LTS_NEG>>n)&1 else 1) if (TONE_MASK>>n)&1 else 0 for v in row] for n,row in enumerate(raw)]
    scalar=snr_gate(h,params['bnn_snr.mem'])
    rms=math.isqrt((scalar['xsum'] << 28)//13)
    reciprocal=(1<<56)//rms if rms else 0
    normalized=[[sat(rnd(v*reciprocal,28),18) for v in row] for row in h]
    base=[[row[0]+row[2],row[1]+row[3]] for row in normalized]
    fp=[signed(w,16) for w in params['bnn_fp_layers.mem']]
    stem=[[0]*64 for _ in range(64)]
    for n in range(64):
        for o in range(64):
            total=(fp[0x500+o]<<14)+sum(normalized[(n+t-2)%64][c]*fp[(o*4+c)*5+t] for c in range(4) for t in range(5))
            stem[n][o]=sat(rnd(total,14),24)
    maps=[stem]
    for b in range(7):maps.append(block(maps[-1],b,params))
    aff=params['bnn_affine.mem']
    bn=[[sat(rnd(maps[7][n][c]*signed(aff[896+c]>>16,20)+(signed(aff[896+c],16)<<16),14),20)
         for c in range(64)] for n in range(64)]
    gate=scalar['g_q15']
    features=[bn[n]+[signed(rnd(gate*v,16),18) for v in base[n]] for n in range(64)]
    result=[]
    for n in range(64):
        components=[]
        for o in range(2):
            total=(fp[0x7d4+o]<<14)+sum(features[(n+t-2)%64][c]*fp[0x540+(o*66+c)*5+t] for c in range(66) for t in range(5))
            delta=sat(rnd(total,12),20)
            out_q=signed(rnd((base[n][o]<<14)+(32768-gate)*delta,11),30)
            components.append(sat(round_even(out_q*rms,32),16) if (TONE_MASK>>n)&1 else 0)
        result.append(components)
    return {'h':result,**scalar,'rms_q':rms,'maps':maps}


def check(params, inputs, outputs, maps=None):
    import numpy as np
    p=parameters(params)
    data=np.load(inputs,allow_pickle=False)
    if data.ndim!=3 or data.shape[1:]!=(64,4) or len(data)==0 or data.dtype.kind not in 'iu':
        raise ValueError('Input NPY must be a nonempty integer [frames,64,4] array')
    with outputs.open(newline='') as f:
        reader=csv.DictReader(f)
        if reader.fieldnames!=['frame','bin','h_i','h_q','noise','snr_q4','g_q15']:raise ValueError('Unexpected output CSV header')
        observed={}
        for row in reader:
            values={k:int(v) for k,v in row.items()}
            key=values['frame'],values['bin']
            if key in observed:raise ValueError('Duplicate output frame/bin')
            observed[key]=values
    if set(observed)!={(f,n) for f in range(len(data)) for n in range(64)}:raise ValueError('Missing or excess output frames/bins')
    map_data=read_maps(maps) if maps else None
    if map_data is not None and set(map_data)!=set(range(len(data))):raise ValueError('Map/input frame identities differ')
    mismatches=[];error_count=0
    def compare(actual,expected,location):
        nonlocal error_count
        if actual!=expected:
            error_count+=1
            if len(mismatches)<20:mismatches.append({'location':location,'actual':actual,'expected':expected})
    for frame,raw in enumerate(data):
        expected=infer(raw.tolist(),p)
        for n in range(64):
            row=observed[frame,n]
            for k,v in zip(('h_i','h_q'),expected['h'][n]):compare(row[k],v,f'{frame}/{n}/{k}')
            for k in ('noise','snr_q4','g_q15'):compare(row[k],expected[k],f'{frame}/{n}/{k}')
        if map_data is not None:
            for m in range(8):
                for n in range(64):
                    for c in range(64):compare(map_data[frame][m][n][c],expected['maps'][m][n][c],f'{frame}/map{m}/{n}/{c}')
    files=[inputs,outputs]+([maps] if maps else [])+[params/name for name in p]
    files += [Path(__file__),Path(__file__).with_name('check_integer_maps.py')]
    return {'status':'PASS' if not error_count else 'FAIL','reference':'independent_python_integer_complete_ce',
        'scope':'Raw signed LTF -> fixed SNR/noise/gate, RMS/normalization, stem, seven blocks, BN/head and H reconstruction. No observed intermediate feeds the reference.',
        'frames':len(data),'h_components':len(data)*128,'scalar_values':len(data)*3,
        'scalar_record_checks':len(data)*64*3,'map_values':len(data)*8*4096 if maps else 0,
        'mismatches':error_count,'examples':mismatches,
        'sources':{str(f.resolve()):hashlib.sha256(f.read_bytes()).hexdigest() for f in files}}


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    for name in ('params','inputs','outputs','output'):ap.add_argument('--'+name,type=Path,required=True)
    ap.add_argument('--maps',type=Path)
    args=ap.parse_args()
    if args.output.exists():ap.error('Output must be new')
    result=check(args.params,args.inputs,args.outputs,args.maps)
    args.output.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k!='sources'}))
    return 0 if result['status']=='PASS' else 1


if __name__=='__main__':raise SystemExit(main())
