-- Run after the exact 0041/0042 + recurring guard and spend fixture.
DO $test$
DECLARE b argus_typesafe_private.typesafe_recurring_spend_baseline%ROWTYPE; after_row jsonb; before_row jsonb;
 s argus_typesafe_private.typesafe_permit_scope%ROWTYPE; n timestamptz:=clock_timestamp();
 review jsonb; raw text; signature text; altered jsonb; debitBefore jsonb; heldBefore jsonb; scopeBefore jsonb;
BEGIN
 SELECT * INTO b FROM argus_typesafe_private.typesafe_recurring_spend_baseline WHERE singleton;
 SELECT * INTO s FROM argus_typesafe_private.typesafe_permit_scope WHERE singleton;
 before_row:=to_jsonb(b);
 scopeBefore:=to_jsonb(s);
 SELECT jsonb_agg(d ORDER BY request_sha) INTO debitBefore FROM argus_typesafe_private.typesafe_recurring_spend_debits d;
 -- Only the disposable fixture expands its hold to the production cardinality.
 INSERT INTO argus_typesafe_private.typesafe_permit_keys(request_sha)
 SELECT encode(sha256(convert_to('renewal-held-'||i,'UTF8')),'hex') FROM generate_series(1,2144) g(i);
 SELECT jsonb_agg(k ORDER BY request_sha) INTO heldBefore FROM argus_typesafe_private.typesafe_permit_keys k WHERE nonce IS NULL;
 review:=jsonb_build_object('format','argus-typesafe-recurring-renewal-v1','epoch_sha',s.epoch_sha,'import_sha',s.import_sha,
  'previous_review_sha',b.review_sha,'evidence_sha',repeat('9',64),'verified_at',floor(extract(epoch FROM n))::bigint,
  'prior_until',floor(extract(epoch FROM b.exclusive_until))::bigint,
  'renewed_until',floor(extract(epoch FROM b.exclusive_until+interval '20 minutes'))::bigint);
 raw:=review::text; signature:=encode(sha256(convert_to(raw,'UTF8')),'hex');
 FOR altered IN SELECT v FROM (VALUES (review||'{"rolling_upper":0}'::jsonb),
    (jsonb_set(review,'{previous_review_sha}',to_jsonb(repeat('0',64)))),
    (jsonb_set(review,'{verified_at}',to_jsonb(floor(extract(epoch FROM n-interval '121 seconds'))::bigint))),
    (jsonb_set(review,'{renewed_until}',to_jsonb(floor(extract(epoch FROM s.provider_end+interval '1 second'))::bigint)))) a(v)
 LOOP
  BEGIN
   PERFORM argus_typesafe_private.typesafe_renew_recurring_evidence_v1(altered::text,encode(sha256(convert_to(altered::text,'UTF8')),'hex'));
   RAISE EXCEPTION 'invalid renewal accepted';
  EXCEPTION WHEN OTHERS THEN IF SQLERRM NOT IN ('typesafe_renewal_unverified_document','typesafe_renewal_stale_or_forked','typesafe_renewal_noncontinuous_window') THEN RAISE; END IF; END;
 END LOOP;
 IF NOT argus_typesafe_private.typesafe_renew_recurring_evidence_v1(raw,signature)
    OR argus_typesafe_private.typesafe_renew_recurring_evidence_v1(raw,signature) THEN
  RAISE EXCEPTION 'renewal acknowledgement/idempotence failed';
 END IF;
 SELECT to_jsonb(t) INTO after_row FROM argus_typesafe_private.typesafe_recurring_spend_baseline t WHERE singleton;
 IF (after_row-ARRAY['review_sha','exclusive_until']) IS DISTINCT FROM (before_row-ARRAY['review_sha','exclusive_until'])
    OR (SELECT to_jsonb(t) FROM argus_typesafe_private.typesafe_permit_scope t WHERE singleton) IS DISTINCT FROM scopeBefore
    OR (SELECT jsonb_agg(d ORDER BY request_sha) FROM argus_typesafe_private.typesafe_recurring_spend_debits d) IS DISTINCT FROM debitBefore
    OR (SELECT jsonb_agg(k ORDER BY request_sha) FROM argus_typesafe_private.typesafe_permit_keys k WHERE nonce IS NULL) IS DISTINCT FROM heldBefore
    OR jsonb_array_length(heldBefore)<>2145
    OR (SELECT count(*) FROM argus_typesafe_private.typesafe_recurring_spend_renewals)<>1 THEN
  RAISE EXCEPTION 'renewal drifted monetary, held or permit state';
 END IF;
 IF argus_typesafe_private.typesafe_recurring_budget_status_v1(s.epoch_sha,s.import_sha,b.review_sha)<>'blocked'
    OR argus_typesafe_private.typesafe_recurring_budget_status_v1(s.epoch_sha,s.import_sha,signature) NOT IN ('wait','ready') THEN
  RAISE EXCEPTION 'review handoff gate incorrect';
 END IF;
END;
$test$;
