-- Run after deploying the HMAC verifier. Provision shield_worker_trigger in
-- Vault separately, with the same private value as the runtime environment.
-- No key is stored in this file, cron.job, or the queued HTTP request.
DO $$ BEGIN
  IF (SELECT count(*) FROM vault.secrets WHERE name='shield_worker_trigger')<>1 THEN
    RAISE EXCEPTION 'A unique private worker trigger must be provisioned first';
  END IF;
END $$;
SELECT cron.schedule('shield-private-media-worker','* * * * *',$job$
  WITH stamp AS (SELECT floor(extract(epoch FROM clock_timestamp()))::bigint::text AS value)
  SELECT net.http_post(
    url:='https://shield-field-evidence.vercel.app/api/v1/internal/worker',
    headers:=jsonb_build_object('Content-Type','application/json','Authorization',
      'SHIELD-HMAC '||stamp.value||':'||encode(extensions.hmac(
        stamp.value||':shield-worker-v1',
        (SELECT decrypted_secret FROM vault.decrypted_secrets WHERE name='shield_worker_trigger'),
        'sha256'),'hex')),
    body:='{}'::jsonb,timeout_milliseconds:=55000)
  FROM stamp;
$job$);
