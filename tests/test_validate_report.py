"""Deterministic tests of consistency checks, NOT tests of actual market demand."""
from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts.validate_report import (
    Result, canonical_url, check_schema_definition, independent_groups,
    load_inputs, parse_json, validate_report, validate_shape,
)

ROOT = Path(__file__).resolve().parents[1]


class ReportValidationTests(unittest.TestCase):
    def setUp(self):
        self.report, self.evidence = load_inputs(ROOT/'examples/discovery/report.json', ROOT/'examples/discovery/evidence.jsonl')
        self.c = self.report['candidates'][0]

    def run_validation(self):
        return validate_report(self.report, self.evidence, allow_synthetic=True)

    def assert_code(self, code):
        result = self.run_validation()
        self.assertIn(code, {i.code for i in result.issues}, result.to_dict())
        self.assertFalse(result.ok, result.to_dict())

    def test_valid_synthetic_example(self):
        result = self.run_validation()
        self.assertTrue(result.ok, result.to_dict())
        self.assertEqual(result.statistics['C001']['independent_signals'], 3)
        self.assertEqual(result.statistics['C001']['recent_signals'], 2)
        self.assertEqual(result.statistics['C001']['commercial_signals'], 2)

    def test_synthetic_rejected_by_default(self):
        result = validate_report(self.report, self.evidence)
        self.assertFalse(result.ok)
        self.assertIn('synthetic.record', {i.code for i in result.issues})

    def test_rejected_example_is_a_valid_report(self):
        report,evidence=load_inputs(ROOT/'examples/rejected/report.json',ROOT/'examples/rejected/evidence.jsonl')
        result=validate_report(report,evidence,allow_synthetic=True)
        self.assertTrue(result.ok,result.to_dict())

    def test_missing_field_does_not_crash(self):
        del self.c['gates']
        self.assert_code('schema.required')

    def test_wrong_root_type(self):
        result=validate_report([],[],allow_synthetic=True)
        self.assertFalse(result.ok)

    def test_wrong_evidence_type(self):
        result=validate_report(self.report,{},allow_synthetic=True)
        self.assertFalse(result.ok)

    def test_invalid_calendar_date(self):
        self.evidence[0]['published_at']='2026-02-30'
        self.assert_code('schema.date')

    def test_non_iso_date(self):
        self.evidence[0]['published_at']='20261201'
        self.assert_code('schema.date')

    def test_future_publication(self):
        self.evidence[0]['published_at']='2026-12-21'
        self.assert_code('date.future')

    def test_future_checked(self):
        self.evidence[0]['checked_at']='2026-12-21'
        self.assert_code('date.future')

    def test_future_demand_event(self):
        self.evidence[0]['event_at']='2027-01-01'
        self.assert_code('date.future_event')

    def test_check_before_publication(self):
        self.evidence[0]['checked_at']='2026-10-01'
        self.assert_code('date.order')

    def test_old_event_in_new_post_is_not_recent(self):
        self.evidence[0]['published_at']='2026-12-19'
        self.evidence[0]['event_at']='2026-02-01'
        self.assert_code('demand.threshold')

    def test_boundary_ninety_days_inclusive(self):
        self.evidence[0]['published_at']=(date(2026,12,20)-timedelta(days=90)).isoformat()
        self.assertTrue(self.run_validation().ok)
        self.evidence[0]['published_at']=(date(2026,12,20)-timedelta(days=91)).isoformat()
        self.assert_code('demand.threshold')

    def test_undated_does_not_count(self):
        self.evidence[0]['published_at']=None
        self.assert_code('demand.threshold')

    def test_snippet_does_not_count(self):
        self.evidence[0]['access']='snippet'
        self.assert_code('demand.threshold')

    def test_unavailable_does_not_count(self):
        self.evidence[0]['access']='unavailable'
        self.assert_code('demand.threshold')

    def test_unknown_actor_does_not_count(self):
        self.evidence[0]['actor_id']=None
        self.assert_code('demand.threshold')

    def test_wrong_icp_does_not_count(self):
        self.evidence[0]['icp_fit']='no'
        self.assert_code('demand.threshold')

    def test_inference_does_not_count(self):
        self.evidence[0]['epistemic_status']='researcher_inference'
        self.assert_code('demand.threshold')

    def test_attention_does_not_count(self):
        self.evidence[0]['commercial_signal']='attention'
        self.assert_code('demand.threshold')

    def test_low_reliability_does_not_count(self):
        self.evidence[0]['reliability']='low'
        self.assert_code('demand.threshold')

    def test_same_actor_is_one_signal(self):
        self.evidence[1]['actor_id']=self.evidence[0]['actor_id']
        self.assert_code('demand.threshold')

    def test_same_company_is_one_signal(self):
        self.evidence[1]['organization_id']=self.evidence[0]['organization_id']
        self.assert_code('demand.threshold')

    def test_reprints_are_one_signal(self):
        self.evidence[1]['origin_id']=self.evidence[0]['origin_id']
        self.assert_code('demand.threshold')

    def test_same_url_tracking_parameters(self):
        self.evidence[1]['url']=self.evidence[0]['url']+'?utm_source=other'
        self.assert_code('demand.threshold')

    def test_transitive_deduplication(self):
        self.evidence[1]['actor_id']=self.evidence[0]['actor_id']
        self.evidence[2]['organization_id']=self.evidence[1]['organization_id']
        self.assertEqual(len(independent_groups(self.evidence[:3])),1)

    def test_pricing_is_not_primary_demand(self):
        self.evidence[1]['source_kind']='pricing'
        self.assert_code('evidence.context')

    def test_job_post_not_verified_payment(self):
        self.evidence[1].update(source_kind='job_post',commercial_signal='verified_payment',payment_for='proposed_product',epistemic_status='observed_fact')
        self.assert_code('payment.classification')

    def test_reported_spend_not_observed_payment(self):
        self.evidence[2]['epistemic_status']='observed_fact'
        self.assert_code('evidence.reported_spend')

    def test_duplicate_evidence_id(self):
        self.evidence.append(deepcopy(self.evidence[0]))
        self.assert_code('id.duplicate')

    def test_duplicate_candidate_id(self):
        self.report['candidates'].append(deepcopy(self.c))
        self.assert_code('id.duplicate')

    def test_unknown_evidence_reference(self):
        self.c['evidence_ids'].append('E999')
        self.assert_code('reference.missing')

    def test_unknown_candidate_reference(self):
        self.evidence[0]['candidate_ids']=['C999']
        self.assert_code('reference.candidate')

    def test_nested_reference_must_belong_to_candidate(self):
        self.c['evidence_ids'].remove('E004')
        self.assert_code('reference.scope')

    def test_evidence_without_candidate_is_allowed_for_unclustered_scan(self):
        extra=deepcopy(self.evidence[4])
        extra.update(id='E099',candidate_ids=[],url='https://example.invalid/unclustered')
        self.evidence.append(extra)
        self.assertTrue(self.run_validation().ok)

    def test_unknown_gate_requires_resolution(self):
        self.c['gates']['demand']['status']='UNKNOWN'
        self.c['verdict']='RESEARCH_MORE'
        self.report['shortlist']=[]
        self.assert_code('gate.next_step')

    def test_fail_gate_cannot_be_outweighed(self):
        self.c['gates']['mvp']['status']='FAIL'
        self.assert_code('verdict.gates')

    def test_research_more_not_shortlisted(self):
        self.c['gates']['demand'].update(status='UNKNOWN',resolve_by='Собрать независимые свидетельства.')
        self.c['verdict']='RESEARCH_MORE'
        self.assert_code('shortlist.eligibility')

    def test_unknown_country_not_payment_eligibility(self):
        self.report['founder']['country']=None
        self.assert_code('access.country')

    def test_unread_sources_do_not_pass_access_gate(self):
        for rec in self.evidence:
            if rec['id'] in ['E006','E008']:
                rec['access']='unavailable'
        self.assert_code('gate.readable')

    def test_score_recalculated(self):
        self.c['weighted_total']=99
        self.assert_code('score.total')

    def test_unknown_score_requires_null_total(self):
        self.c['scores']['demand']['value']=None
        self.assert_code('score.unknown')

    def test_nondefault_policy_requires_reason(self):
        self.report['policy']['lookback_days']=120
        self.assert_code('policy.override')

    def test_invalid_policy_weights(self):
        self.report['policy']['weights']['demand']=40
        self.report['policy']['override_reason']='Тест изменения весов.'
        self.assert_code('policy.weights')

    def test_partial_time_cannot_keep_fulltime_budget(self):
        self.report['founder']['hours_per_week']=10
        self.assert_code('capacity.hours')

    def test_mvp_capacity_blocks_pass(self):
        self.report['founder']['effective_build_hours']=60
        self.assert_code('mvp.capacity')

    def test_mvp_calendar_blocks_pass(self):
        self.c['mvp']['total_calendar_days']=60
        self.assert_code('mvp.calendar')

    def test_mvp_total_is_recalculated(self):
        self.c['mvp']['total_hours_high']=100
        self.assert_code('mvp.total')

    def test_unknown_dependency_blocks_pass(self):
        self.c['mvp']['dependencies'][0]['status']='unverified'
        self.assert_code('mvp.dependency')

    def test_dependency_wait_cannot_exceed_calendar(self):
        self.c['mvp']['dependencies'][0]['lead_time_days']=40
        self.assert_code('mvp.lead_time')

    def test_dependency_needs_evidence(self):
        self.c['mvp']['dependencies'][0]['evidence_ids']=[]
        self.assert_code('mvp.dependency_evidence')

    def test_cash_calculation(self):
        self.c['economics']['scenarios'][0]['surplus_before_founder_pay_and_tax']=900
        self.assert_code('economics.total')

    def test_support_capacity(self):
        self.report['founder']['max_support_hours_week']=0.5
        self.assert_code('economics.capacity')

    def test_primary_channel_rules_unknown(self):
        self.c['distribution']['primary']['rules_check']['status']='unknown'
        self.assert_code('channel.unknown')

    def test_promotion_budget(self):
        self.report['founder']['promotion_budget']=20
        self.assert_code('channel.budget')

    def test_missing_fact_source(self):
        self.c['claims'][1]['evidence_ids']=[]
        self.assert_code('claim.evidence')

    def test_claim_fact_needs_observed_support(self):
        self.c['claims'][1]['evidence_ids']=['E002']
        self.assert_code('claim.fact')

    def test_assumption_needs_limitation(self):
        self.c['claims'][3]['limitation']=None
        self.assert_code('claim.limitation')

    def test_build_without_payment_fails(self):
        self.c['verdict']='BUILD_CANDIDATE'
        self.assert_code('payment.build')

    def _paid_test(self):
        self.c['verdict']='BUILD_CANDIDATE'
        exp=self.c['experiment']
        exp.update(outcome='pass',actual={'contacts':30,'conversations':5,'paid_pilots':2},payment_evidence_ids=['E009','E010'])
        for i in (9,10):
            record=deepcopy(self.evidence[0])
            record.update(id=f'E{i:03}',url=f'https://example.invalid/payment-{i}',source_kind='experiment_artifact',
                actor_id=f'paid-{i}',organization_id=f'paid-org-{i}',origin_id=f'payment-{i}',
                commercial_signal='verified_payment',epistemic_status='observed_fact',payment_for='proposed_product',
                published_at='2026-12-18',event_at='2026-12-18')
            self.evidence.append(record)
            self.c['evidence_ids'].append(record['id'])

    def test_build_with_two_independent_payment_artifacts(self):
        self._paid_test()
        result=self.run_validation()
        self.assertTrue(result.ok,result.to_dict())

    def test_payment_for_competitor_not_our_product(self):
        self._paid_test()
        self.evidence[-1]['payment_for']='existing_solution'
        self.assert_code('payment.invalid')

    def test_two_receipts_same_buyer_are_one_pilot(self):
        self._paid_test()
        self.evidence[-1]['actor_id']=self.evidence[-2]['actor_id']
        self.assert_code('payment.coverage')

    def test_success_below_predeclared_target(self):
        self._paid_test()
        self.c['experiment']['actual']['conversations']=2
        self.assert_code('experiment.threshold')

    def test_planned_test_cannot_claim_actuals(self):
        self.c['experiment']['actual']={'contacts':0,'conversations':0,'paid_pilots':0}
        self.assert_code('experiment.planned')

    def test_failed_test_cannot_remain_recommended(self):
        self.c['experiment'].update(outcome='fail',actual={'contacts':30,'conversations':1,'paid_pilots':0})
        self.assert_code('experiment.failed')

    def test_refresh_requires_history(self):
        self.report['mode']='refresh'
        self.assert_code('refresh.history')

    def test_refresh_with_global_change(self):
        self.report['mode']='refresh'
        self.report['previous_run']={'run_id':'old-run','report_ref':'previous/report.json'}
        self.report['change_log']=[{'candidate_id':None,'change':'Переоценены даты; иных изменений нет.','evidence_ids':[]}]
        self.assertTrue(self.run_validation().ok)

    def test_empty_shortlist_and_no_candidates_is_valid(self):
        self.report.update(candidates=[],shortlist=[])
        self.report['search']['queries']=[]
        self.assertTrue(validate_report(self.report,[],allow_synthetic=True).ok)

    def test_path_traversal_is_rejected(self):
        self.evidence[0]['artifact_ref']='../private/file.md'
        self.assert_code('evidence.artifact_path')

    def test_windows_absolute_artifact_path_is_rejected(self):
        self.evidence[0]['artifact_ref']='C:\\private\\file.md'
        self.assert_code('evidence.artifact_path')

    def test_credentials_in_url_rejected(self):
        self.evidence[0]['url']='https://secret:token@host.test/page'
        self.assert_code('schema.uri')

    def test_placeholder_cannot_be_marked_real(self):
        self.evidence[0]['synthetic']=False
        self.assert_code('evidence.placeholder')

    def test_infinite_number_is_rejected(self):
        self.c['weighted_total']=float('inf')
        self.assert_code('schema.type')

    def test_boolean_is_not_a_score(self):
        self.c['scores']['demand']['value']=True
        self.assert_code('schema.type')

    def test_huge_integer_is_rejected_without_overflow(self):
        self.c['weighted_total']=10**400
        self.assert_code('schema.range')

    def test_duplicate_json_keys_rejected(self):
        with self.assertRaises(ValueError):
            parse_json('{"a":1,"a":2}')

    def test_nan_literal_rejected(self):
        with self.assertRaises(ValueError):
            parse_json('{"a":NaN}')

    def test_unknown_schema_keyword_fails_closed(self):
        with self.assertRaises(ValueError):
            check_schema_definition({'type':'string','allOf':[]})

    def test_url_canonicalization_keeps_comment_anchor(self):
        self.assertEqual(canonical_url('https://site.test/thread/?utm_source=x&comment=7#c7'),
                         'https://site.test/thread?comment=7#c7')


class CliTests(unittest.TestCase):
    def cli(self,*extra):
        return subprocess.run([sys.executable,str(ROOT/'scripts/validate_report.py'),
            str(ROOT/'examples/discovery/report.json'),str(ROOT/'examples/discovery/evidence.jsonl'),*extra],
            capture_output=True,text=True,cwd=ROOT,timeout=20)

    def test_cli_json_success(self):
        p=self.cli('--allow-synthetic','--json')
        self.assertEqual(p.returncode,0,p.stderr+p.stdout)
        self.assertTrue(json.loads(p.stdout)['ok'])

    def test_cli_blocks_synthetic(self):
        p=self.cli('--json')
        self.assertEqual(p.returncode,1)
        self.assertFalse(json.loads(p.stdout)['ok'])

    def test_cli_strict_fails_test_warning(self):
        p=self.cli('--allow-synthetic','--strict','--json')
        self.assertEqual(p.returncode,1)
        self.assertEqual(json.loads(p.stdout)['exit_code'],1)

    def test_cli_missing_file(self):
        p=subprocess.run([sys.executable,str(ROOT/'scripts/validate_report.py'),'missing-report.json','missing-evidence.jsonl','--json'],capture_output=True,text=True,cwd=ROOT,timeout=20)
        self.assertEqual(p.returncode,2)
        self.assertIn('input_error',json.loads(p.stdout))

    def test_bad_jsonl_reports_line(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'bad.jsonl'
            p.write_text('{bad json}\n',encoding='utf-8')
            with self.assertRaisesRegex(ValueError,':1:'):
                load_inputs(ROOT/'examples/discovery/report.json',p)


if __name__=='__main__':
    unittest.main()
