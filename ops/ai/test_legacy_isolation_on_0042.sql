-- Offline after exact 0041/0042 and standalone install only; not a production script.
CREATE ROLE isolation_fixture_unapproved;
-- Offline 2143/2 fixture only: prove independent hold and atomic later upgrade.
DO $test$
DECLARE
 n timestamptz:=clock_timestamp();
 epoch bigint:=floor(extract(epoch FROM n))::bigint;
 utc date:=(n AT TIME ZONE 'UTC')::date;
 head jsonb:=jsonb_build_object('id','fixture-isolation-head-001','sha',repeat('a',64),'first',1,'last',9);
 tomb jsonb;
 cut jsonb;
 raw jsonb;
 cfg jsonb;
 candidate jsonb;
 proj jsonb;
 digest text;
BEGIN
 SELECT jsonb_agg(k ORDER BY k) INTO tomb
 FROM (SELECT encode(sha256(convert_to('legacy-fixture-'||i,'UTF8')),'hex') AS k
       FROM generate_series(1,2145) g(i)) t;
 raw:=jsonb_build_object('format','argus-typesafe-legacy-isolation-v1','ledger_sha',repeat('1',64),
  'tombstones_sha',encode(sha256(convert_to(tomb::text,'UTF8')),'hex'),'blocked_request_sha',tomb,
  'completed',2143,'unknown',2,'first_read_at',epoch-2,'second_read_at',epoch-1,'drained_at',epoch-30);
 digest:=encode(sha256(convert_to(raw::text,'UTF8')),'hex');
 IF EXISTS(SELECT 1 FROM argus_typesafe_private.argus_typesafe_checkpoint) OR
    NOT argus_typesafe_private.typesafe_hold_legacy_isolation_v1(raw::text,digest) THEN
  RAISE EXCEPTION 'hold depended on a checkpoint';
 END IF;
 IF (SELECT count(*) FROM argus_typesafe_private.typesafe_permit_keys WHERE nonce IS NULL)<>2145 OR
    EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_scope) OR
    EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_days) OR
    argus_typesafe_private.typesafe_hold_legacy_isolation_v1(raw::text,digest) THEN
  RAISE EXCEPTION 'hold verification staged permit state or was not idempotent';
 END IF;
 cut:=tomb-0;
 raw:=jsonb_set(jsonb_set(raw,'{blocked_request_sha}',cut),'{tombstones_sha}',
          to_jsonb(encode(sha256(convert_to(cut::text,'UTF8')),'hex')));
 BEGIN
  PERFORM argus_typesafe_private.typesafe_hold_legacy_isolation_v1(raw::text,encode(sha256(convert_to(raw::text,'UTF8')),'hex'));
  RAISE EXCEPTION 'short historical floor accepted';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'canary_isolation_incomplete' THEN RAISE; END IF; END;
 IF has_function_privilege('isolation_fixture_unapproved','argus_typesafe_private.typesafe_hold_legacy_isolation_v1(text,text)','execute') THEN
  RAISE EXCEPTION 'default grant must not expose isolation';
 END IF;
END;
$test$;
