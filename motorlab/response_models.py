"""Closed-loop discrete position models. No inference of open-loop plant constants."""
import math
import numpy as np
from .models import field


def simulate(model,u):
    lag=model["lag"]
    y=np.zeros(len(u))
    for k in range(lag,len(u)-1):
        y[k+1]=model["a"]*y[k]+model.get("a2",0)*(y[k-1] if k else 0)+model["b"]*u[k-lag]
    return y


def second_order(rows,dt):
    u,y=np.asarray([(row[2],row[3]) for row in rows],float).T
    u-=u[0]
    y-=y[0]
    changes=np.flatnonzero(np.diff(u))
    if len(changes)<80 or np.ptp(y)<5:
        return None
    cut=int(changes[len(changes)*2//3])
    end=int(changes[-1])+2
    if cut<25 or np.ptp(y[cut:end])<5:
        return None
    best=None
    for lag in range(21):
        X=np.column_stack((y[20:cut-1],y[19:cut-2],u[20-lag:cut-1-lag]))
        coeff,_,rank,sv=np.linalg.lstsq(X,y[21:cut],rcond=None)
        if rank!=3 or sv[-1]<1e-8*sv[0]:
            continue
        a,c,b=map(float,coeff)
        poles=np.roots([1,-a,-c])
        if b<=0 or np.max(np.abs(poles))>=1 or np.min(np.abs(poles))<1e-6:
            continue
        mse=float(np.mean((X@coeff-y[21:cut])**2))
        if best is None or mse<best[0]:
            best=mse,dict(a=a,a2=c,b=b,lag=lag,dt=dt)
    if not best or best[1]["lag"]==20:
        return None
    m=best[1]
    score=1-float(np.mean((simulate(m,u[:end])[cut:]-y[cut:end])**2))/float(np.var(y[cut:end]))
    if not math.isfinite(score) or score<.9:
        return None
    return m


def validate(models,u,y,minimum):
    scores={}
    winner=None
    for name,m in models.items():
        if not m:
            continue
        mse=float(np.mean((simulate(m,u)-y)**2))
        score=1-mse/float(np.var(y))
        if not math.isfinite(score):
            continue
        scores[name]=dict(r2=score,rmse=math.sqrt(mse),passed=score>=minimum)
        if score>=minimum and (winner is None or score>scores[winner]["r2"]+1e-8):
            winner=name
    return scores,winner


def describe(result,m):
    a,b,c=m["a"],m["b"],m.get("a2",0)
    dt,lag=m["dt"],m["lag"]
    if "a2" in m:
        result["gain"]=field(b/(1-a-c),"pulse/pulse","identified")
        result["time_constant"]=field(unit="s")
        result["delay"]=field(lag*dt,"s","identified")
        result["discrete_model"]=field(dict(m,equation="y[k+1]=a*y[k]+a2*y[k-1]+b*u[k-lag]"),
                                          "a,a2,b [1], lag [sample], dt [s]","identified")
        result["transfer_function"]=field(f"{b} z^-{lag+1} / (1 - ({a}) z^-1 - ({c}) z^-2)",
                                          "pulse/pulse","identified")
        roots=np.roots([1,-a,-c])
        if np.iscomplexobj(roots) and abs(roots[0].imag)>1e-6:
            p=np.log(roots[0])/dt
            result["damping_ratio"]=field(float(-p.real/abs(p)),"1","identified")
            result["natural_frequency"]=field(float(abs(p)/(2*math.pi)),"Hz","identified")
    matrices=dict(A=[[a,c],[1,0]],B=[[b],[0]],C=[[1,0]],D=[[0]]) if "a2" in m else dict(
        A=[[a]],B=[[b]],C=[[1]],D=[[0]])
    result["state_space"]=field(dict(matrices,dt=dt,input_delay_samples=lag),
                                "discrete position pulse, dt [s]","identified")
