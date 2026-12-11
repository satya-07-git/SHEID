"""Authenticated bounded execution of the existing durable database job queue."""
import hmac
import hashlib
import os
import re
import time
import httpx
from fastapi import HTTPException, Request
from .db import transaction,one


def run_jobs(request:Request):
    secret=os.environ.get('SHIELD_WORKER_TRIGGER_SECRET','')
    provided=request.headers.get('authorization','')
    match=re.fullmatch(r'SHIELD-HMAC ([0-9]{10}):([a-f0-9]{64})',provided)
    valid=False
    if len(secret)>=32 and match and abs(time.time()-int(match[1]))<=90:
        expected=hmac.new(secret.encode(),(match[1]+':shield-worker-v1').encode(),hashlib.sha256).hexdigest()
        valid=hmac.compare_digest(match[2],expected)
    if not valid:
        raise HTTPException(401,'Worker authorization required.')
    from . import worker
    # A transaction-scoped lock is released even on process termination.
    with transaction() as c:
        if not one(c,'SELECT pg_try_advisory_xact_lock(730198) AS acquired')['acquired']:
            return {'processed':0,'busy':True}
        if hasattr(worker.OBJECTS,'client'):worker.OBJECTS.client.timeout=httpx.Timeout(8)
        deadline=time.monotonic()+35
        processed=0
        tenants=worker.tenant_ids()
        # State repair always precedes processing; sustained load cannot starve it.
        for tenant in tenants:worker.repair(tenant)
        maintenance_deadline=min(deadline,time.monotonic()+8)
        for tenant in tenants:
            if time.monotonic()>=maintenance_deadline:break
            worker.sweep(tenant,deadline=maintenance_deadline)
        while time.monotonic()<deadline and processed<12:
            found=False
            for tenant in tenants:
                if time.monotonic()>=deadline or processed>=12:break
                job=worker.claim(tenant)
                if job:
                    worker.process(job);processed+=1;found=True
            if not found:break
    return {'processed':processed,'busy':False}
