from dataclasses import replace

from renewalerts.reminder_launches.service import head
from renewalerts.reader_request.service import prepare
from renewalerts.notice_candidates.service import retrieve
from renewalerts.reader_strata.service import decide
from renewalerts.exposure_monitor.service import snapshot
from renewalerts.primitives import Problem, RequestFrame
from tests import Workspace


class TestDecision(Workspace):
    def choose(self, *, facts=None, altered=None, at=None):
        with self.desk.store.transaction() as tx:
            edition=head(tx)
            live=snapshot(tx,edition,self.at if at is None else at)
        frame=RequestFrame.read({**self.case['normal'],'facts':facts or self.case['normal']['facts'],
                                'at':self.at if at is None else at},self.reader)
        terms=prepare(frame,edition)
        supply=retrieve(terms,edition,frame,live)
        if altered is not None:
            hits=[]
            for hit in supply.hits:
                row=hit.row
                if row['key']=='desk-a':
                    row={**row,'fields':{**row['fields'],**altered}}
                hits.append(replace(hit,row=row))
            supply=replace(supply,hits=tuple(hits))
        return decide(supply,live,frame,terms,edition),supply

    def test_business_rules_select_expected_result(self):
        self.install_catalog()
        self.install_observations()
        choices, evidence=self.choose()
        self.assertGreater(len(evidence.hits),0)
        self.assertEqual(choices.allowed[0].reason,self.case['expect']['baseline'])
        self.assertTrue(choices.allowed[0].details)

    def test_not_eligible_to_renew(self):
        self.install_catalog()
        self.install_observations()
        choices, _ = self.choose(facts={**self.case['normal']['facts'], **{'renewals_left': 0}})
        self.assertIn('NOT_ELIGIBLE_TO_RENEW',{entry.reason for entry in choices.withheld})

    def test_domain_signal_changes_fulfillment_or_visible_results(self):
        self.install_catalog()
        self.install_observations()
        before,_=self.choose()
        for event in self.case['after']:
            self.desk.update(event)
        after,_=self.choose(at=self.at+90)
        evidence = [(r.hit.row['key'],r.reason,r.details) for r in after.allowed]
        previous = [(r.hit.row['key'],r.reason,r.details) for r in before.allowed]
        self.assertNotEqual(evidence,previous)
        self.assertEqual(after.allowed[0].reason, 'SRM_BREAKER_OPEN')

    def test_each_candidate_has_exactly_one_disposition(self):
        self.install_catalog()
        self.install_observations()
        choices, supply=self.choose()
        accepted=[entry.hit.row['key'] for entry in (*choices.allowed,*choices.withheld)]
        self.assertCountEqual(accepted,[hit.row['key'] for hit in supply.hits])
        self.assertTrue(all(hit.hit.edition==1 for hit in choices.allowed))

    def test_rejects_unknown_request_facts(self):
        self.install_catalog()
        with self.assertRaisesRegex(Problem,'UNKNOWN_QUERY_FACT'):
            self.choose(facts={**self.case['normal']['facts'],'undefined-runtime-fact':123})

    def test_empty_query_evidence_does_not_admit_out_of_domain_candidate(self):
        self.install_catalog()
        request={**self.case['normal'],'query':'zxqvvpermuted','request':'foreign-input'}
        result=self.desk.lookup(request,self.reader)
        self.assertEqual(result['rows'],[])
        self.assertEqual(result['metrics']['considered'],0)

    def lookup(self, request, actor=None):
        return self.desk.lookup(request, self.reader if actor is None else actor)

    def test_short_query_backfills_missing_partner_and_keeps_healthy_standard(self):
        # 短查询只经单路召回 standard 时，补入同计划可见的 assist 凑齐配比，
        # 但仍把健康的 standard 入口返回给读者。
        self.install_catalog()
        result = self.lookup({**self.case['normal'], 'request': 'short-query', 'query': '延长 天数'})
        self.assertEqual(result['status'], 'matched')
        self.assertEqual([row['key'] for row in result['rows']], ['desk-b'])
        self.assertEqual(result['rows'][0]['reason'], 'STANDARD_ROUTE_FALLBACK')
        self.assertEqual(result['filters'].get('PLAN_PARTNER_BACKFILLED'), 1)
        self.assertEqual(result['metrics']['considered'],
                         result['metrics']['eligible'] + result['metrics']['withheld'])

    def test_blocked_assist_falls_back_to_healthy_standard(self):
        # 辅助通道因失配/停用熔断后，仍要返回健康的标准入口，而不是整组拒证。
        self.install_catalog()
        self.desk.update({'event': 'blk-a', 'target': 'desk-a', 'revision': 1,
                          'kind': 'block', 'at': self.at, 'data': {}})
        result = self.lookup({**self.case['normal'], 'request': 'blocked-assist'})
        self.assertEqual(result['status'], 'matched')
        self.assertEqual([row['key'] for row in result['rows']], ['desk-b'])
        self.assertEqual(result['rows'][0]['reason'], 'STANDARD_ROUTE_FALLBACK')
        self.assertNotIn('PLAN_PARTNER_BACKFILLED', result['filters'])

    def test_narrowed_assist_authorization_falls_back_to_standard(self):
        self.install_catalog()
        self.desk.update({'event': 'acc-a', 'target': 'desk-a', 'revision': 1,
                          'kind': 'access', 'at': self.at, 'data': {'roles': ['reviewer']}})
        result = self.lookup({**self.case['normal'], 'request': 'narrowed-assist'})
        self.assertEqual([row['key'] for row in result['rows']], ['desk-b'])
        self.assertEqual(result['rows'][0]['reason'], 'STANDARD_ROUTE_FALLBACK')

    def test_withdrawn_assist_falls_back_to_standard(self):
        self.install_catalog()
        self.desk.stage({'batch': 'drop-assist', 'rows': [{'key': 'desk-a', 'revision': 2, 'withdraw': True}]})
        self.desk.release({'expected': 1, 'batch': 'drop-assist', 'at': self.at})
        result = self.lookup({**self.case['normal'], 'request': 'assist-withdrawn'})
        self.assertEqual(result['status'], 'matched')
        self.assertEqual([row['key'] for row in result['rows']], ['desk-b'])
        self.assertEqual(result['rows'][0]['reason'], 'STANDARD_ROUTE_FALLBACK')

    def test_restricted_template_cannot_backfill_the_partner_arm(self):
        # 权限受限（仅 reviewer）的 assist 模板不能拿来给 reader 凑数；
        # 此时没有可补位的伙伴臂，单独的健康 standard 仍以降级理由返回。
        self.install_catalog()
        self.desk.update({'event': 'acc-a', 'target': 'desk-a', 'revision': 1,
                          'kind': 'access', 'at': self.at, 'data': {'roles': ['reviewer']}})
        shipment = {'batch': 'restricted-partner', 'rows': [{
            'key': 'desk-a2', 'revision': 1, 'label': '他营活动复核', 'body': '积分兑换活动说明。',
            'market': 'readers', 'group': 'x', 'opens': self.at - 3600, 'closes': self.at + 3600,
            'audience': ['reviewer'], 'tags': ['活动'],
            'fields': {'age_band': 'all', 'arm': 'assist', 'basis_points': 9000, 'campaign': 'renewal',
                       'horizon': 86400, 'min_events': 4, 'srm_threshold': 3.84}}]}
        self.desk.stage(shipment)
        self.desk.release({'expected': 1, 'batch': 'restricted-partner', 'at': self.at})
        result = self.lookup({**self.case['normal'], 'request': 'no-restricted-backfill', 'query': '延长 天数'})
        self.assertEqual([row['key'] for row in result['rows']], ['desk-b'])
        self.assertNotIn('desk-a2', [row['key'] for row in result['rows']])
        self.assertNotIn('PLAN_PARTNER_BACKFILLED', result['filters'])

    def test_non_complementary_split_cannot_backfill_the_partner_arm(self):
        # 伙伴臂配比必须与已召回臂凑成同一计划的完整配比（合计 10000 基点），
        # 否则不能补位；健康 standard 仍单独降级返回。
        self.install_catalog()
        self.desk.stage({'batch': 'withdraw-assist',
                         'rows': [{'key': 'desk-a', 'revision': 2, 'withdraw': True}]})
        self.desk.release({'expected': 1, 'batch': 'withdraw-assist', 'at': self.at})
        base = self.case['feed']['rows'][0]
        bad_split = [{**base, 'key': 'desk-bad', 'revision': 1, 'label': '配比异常复核',
                      'body': '配比不互补。', 'group': 'z', 'tags': ['配比'],
                      'fields': {**base['fields'], 'basis_points': 5000}}]
        batch = self.desk.stage({'batch': 'bad-split', 'rows': bad_split})
        self.desk.release({'expected': 2, 'batch': batch['batch'], 'at': self.at})
        result = self.lookup({**self.case['normal'], 'request': 'bad-split', 'query': '延长 天数'})
        self.assertEqual([row['key'] for row in result['rows']], ['desk-b'])
        self.assertNotIn('desk-bad', [row['key'] for row in result['rows']])
        self.assertNotIn('PLAN_PARTNER_BACKFILLED', result['filters'])

    def test_off_topic_same_arm_template_cannot_backfill(self):
        # work-notice 虽是 standard 臂，但标签自成一体（register-bridge）、与续借主题无关，
        # 不能在 standard 缺失时被当成配比搭档凑数。
        self.install_catalog()
        self.desk.update({'event': 'blk-b', 'target': 'desk-b', 'revision': 1,
                          'kind': 'block', 'at': self.at, 'data': {}})
        result = self.lookup({**self.case['normal'], 'request': 'no-offtopic-backfill'})
        self.assertEqual(result['status'], 'insufficient_evidence')
        self.assertNotIn('work-notice', [row['key'] for row in result['rows']])
        self.assertNotIn('PLAN_PARTNER_BACKFILLED', result['filters'])

    def test_backfill_partner_shares_the_plan_topic_tags(self):
        # 正向对照：同计划、共享续借标签、配比互补的伙伴臂应当被补位。
        self.install_catalog()
        result = self.lookup({**self.case['normal'], 'request': 'topic-backfill', 'query': '延长 天数'})
        self.assertEqual(result['filters'].get('PLAN_PARTNER_BACKFILLED'), 1)
        self.assertEqual([row['key'] for row in result['rows']], ['desk-b'])

    def test_unsupported_channel_is_rejected(self):
        # verify_need 此前是无法调用的死代码；现在不支持的通道必须显式拒绝。
        self.install_catalog()
        facts = {**self.case['normal']['facts'], 'mode': 'carrier-pigeon'}
        with self.assertRaisesRegex(Problem, 'RENEWAL_CHANNEL_UNAVAILABLE'):
            self.choose(facts=facts)
