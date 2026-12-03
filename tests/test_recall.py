from dataclasses import replace

from renewalerts.reminder_launches.service import head
from renewalerts.reader_request.service import prepare
from renewalerts.notice_candidates.postings import rank_fuse
from renewalerts.notice_candidates.service import retrieve
from renewalerts.exposure_monitor.contracts import LiveView, Signal
from renewalerts.primitives import Problem, RequestFrame
from tests import Workspace


class TestRecall(Workspace):
    def search(self, *, state=None, at=None, query=None):
        with self.desk.store.transaction() as tx:
            current = head(tx)
        request = {**self.case['normal'],'at':self.at if at is None else at}
        if query is not None:
            request['query'] = query
        frame = RequestFrame.read(request,self.reader)
        terms = prepare(frame,current)
        health = LiveView(current.number,1,state or {})
        return retrieve(terms,current,frame,health)

    def test_rank_fusion_is_invariant_under_channel_scaling(self):
        # TRAP-50: unrelated scales must not swamp the other retrieval path.
        raw = {'lex':{'first':2,'second':1},'metadata':{'second':500,'first':2}}
        expected = rank_fuse(raw,20)
        scaled = {**raw,'metadata':{'second':500_000_000,'first':2_000_000}}
        self.assertEqual(rank_fuse(scaled,20),expected)
        self.assertAlmostEqual(expected['first'][0],1/29+1/30)
        self.assertEqual(expected['first'][1],('lex','metadata'))

    def test_all_masked_returns_empty(self):
        # TRAP-35: an empty authorized set cannot cause an invalid score or ranking.
        self.install_catalog()
        live={row['key']:Signal(blocked=True) for row in self.case['feed']['rows']}
        results = self.search(state=live)
        self.assertEqual(results.hits,())
        self.assertEqual(results.pool_size,0)
        self.assertEqual(sum(results.route_counts.values()),0)

    def test_protected_documents_absent_from_retrieval(self):
        self.install_catalog()
        candidates=self.search().hits
        self.assertIn('desk-a',{hit.row['key'] for hit in candidates})
        self.assertTrue(all(hit.row['key']!='restricted-proof' for hit in candidates))
        self.assertTrue(all(hit.edition==1 for hit in candidates))

    def test_expiry_is_half_open(self):
        # TRAP-23: the end boundary belongs to the following interval.
        self.install_catalog()
        row=self.case['feed']['rows'][0]
        self.assertIn('desk-a',{hit.row['key'] for hit in self.search(at=row['closes']-1).hits})
        self.assertNotIn('desk-a',{hit.row['key'] for hit in self.search(at=row['closes']).hits})

    def test_exclusion_applies_to_every_channel(self):
        self.install_catalog()
        term=self.case['feed']['rows'][0]['tags'][0]
        result=self.search(query=self.case['normal']['query']+' -'+term)
        self.assertEqual(result.hits,())

    def test_retrieval_is_version_bound(self):
        self.install_catalog()
        with self.desk.store.transaction() as tx:
            catalog=head(tx)
        frame=RequestFrame.read(self.case['normal'],self.reader)
        terms=replace(prepare(frame,catalog),stamp='outdated')
        with self.assertRaisesRegex(Problem,'RETRIEVAL_VERSION_CHANGED'):
            retrieve(terms,catalog,frame,LiveView(catalog.number,0,{}))

    def _publish_revision(self, revised, aliases=None):
        with self.desk.store.transaction() as tx:
            current = head(tx).number
        if current == 0:
            self.install_catalog()
            expected = 1
        else:
            expected = current
        batch = self.desk.stage({'batch': 'revised-catalog', 'rows': revised})
        self.desk.release({'expected': expected, 'batch': batch['batch'],
                           'aliases': self.case['aliases'] if aliases is None else aliases, 'at': self.at})

    def test_template_revision_changes_rare_term_recall(self):
        # 模板改版引入新的稀有词后，新发布版必须能召回新词；旧版索引不得残留。
        rare = '复核'
        self.assertNotIn('desk-a', {hit.row['key'] for hit in self.search(query=rare).hits})
        self._publish_revision([{**self.case['feed']['rows'][0], 'revision': 2,
                                 'label': '续期办理入口复核',
                                 'tags': ['图书', '续借', '复核']}])
        after = self.search(query=rare)
        keys = {hit.row['key'] for hit in after.hits}
        self.assertIn('desk-a', keys)
        self.assertTrue(all(hit.edition == 2 for hit in after.hits))

    def test_withdrawn_template_leaves_the_inverted_set(self):
        # 撤回后的模板必须从倒排集合消失，稀有词不再把它召回。
        self.install_catalog()
        self._publish_revision([{'key': 'desk-a', 'revision': 2, 'withdraw': True}])
        result = self.search()
        self.assertNotIn('desk-a', {hit.row['key'] for hit in result.hits})
        # 仍可见的 standard 入口不受影响。
        self.assertIn('desk-b', {hit.row['key'] for hit in result.hits})

    def test_backfill_only_uses_templates_visible_to_this_library(self):
        # 补位行必须同馆（market）、在生效窗口内；他馆或未生效记录不能凑数。
        self.install_catalog()
        # early-proof 是同馆但未到 opens 的 assist，不能被补位；可见 assist desk-a 被阻断后，
        # 不存在合格伙伴臂，检索只返回 standard。
        self.desk.update({'event': 'blk-a', 'target': 'desk-a', 'revision': 1,
                          'kind': 'block', 'at': self.at, 'data': {}})
        result = self.search(query='延长 天数')
        keys = {hit.row['key'] for hit in result.hits}
        self.assertIn('desk-b', keys)
        self.assertNotIn('early-proof', keys)
        self.assertNotIn('desk-a', keys)
