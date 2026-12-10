"""Model-readable reports keep exact observations without repeated reporter frames."""

import copy
import json
import unittest

from arcgen import evidence_view


class EvidenceViewTest(unittest.TestCase):
    def test_group_reference_keeps_source_step_and_exact_group_values(self):
        message = 'Expected: "  12 | record  "\nReceived: "  at location  "\nCall log:\n- observed live value'
        original = {'passed':0, 'total':1, 'exit':1, 'errors':{'E':message},
            'tests':{'CASE update':{'passed':False,'error':'E','failed_operation':{'operation':'toHaveText'},
                'steps':[{'title':'STEP Then observe persisted content','duration':21,
                    'error':{'message':'\x1b[31m'+message+'\x1b[0m',
                        'stack':'private stack', 'snippet':'private test source',
                        'location':{'file':'private.spec.ts','line':9}},
                    'steps':[{'title':'readback','duration':2}]}]}}}
        before = copy.deepcopy(original)
        view = json.loads(evidence_view.dumps(original))
        self.assertEqual(original, before)
        self.assertEqual(view['errors'], original['errors'])
        self.assertEqual(view['tests']['CASE update']['steps'], [{
            'title':'STEP Then observe persisted content','duration':21,'error':{'group_error':'E'},
            'steps':[{'title':'readback','duration':2}]}])
        self.assertEqual(view['tests']['CASE update']['failed_operation'], {'operation':'toHaveText'})

    def test_distinct_messages_values_and_causes_survive_without_source_frames(self):
        original = {'errors':{'E':'Expected: 2\nReceived: 3'}, 'tests':{'CASE':{'error':'E','steps':[
            {'title':'outer','error':{'message':'Expected: 2\nReceived: 4','subtitle':'creation',
                'cause':{'message':'nested detail','stack':'private trace','snippet':'private body',
                    'value':{'stack':'business field','snippet':'business text'}}}},
            {'title':'non-error throw','error':{'value':'throw this value','location':{'line':3}}},
            {'title':'stack only','error':{'stack':'private trace'}},
            {'title':'empty','error':{}},
            {'title':'container','steps':[{'title':'nested','error':{'message':'Expected: 2\nReceived: 3'}}]}
        ]}}}
        view = evidence_view.report(original)['tests']['CASE']['steps']
        self.assertEqual(view[0]['error'], {'message':'Expected: 2\nReceived: 4','subtitle':'creation',
            'cause':{'message':'nested detail','value':{'stack':'business field','snippet':'business text'}}})
        self.assertEqual(view[1]['error'], {'value':'throw this value'})
        self.assertEqual(view[2]['error'], {'recorded':True})
        self.assertEqual(view[3]['error'], {})
        self.assertEqual(view[4]['steps'][0]['error'], {'group_error':'E'})

    def test_projection_does_not_sanitize_business_observations_or_merge_near_matches(self):
        values = ['Expected: 2\nReceived: 3 ', 'Expected: 2\nReceived: 30', 'different', '']
        payload = {'stack':'user stack field','snippet':'user snippet','location':'user location'}
        original = {'passed':1,'total':2,'errors':{'E':'Expected: 2\nReceived: 3'},'server_log':'source stack log',
            'tests':{'CASE':{'error':'E','aria':'visible page','apiErrors':[payload],
                'steps':[{'error':{'message':text}} for text in values]},
                'NO-GROUP':{'error':'absent','steps':[{'error':{'message':'different'}}]}}}
        view = evidence_view.report(original)
        self.assertEqual(view, original)
        for report in ({'build_error':'app code'}, {'tests':None}, {'tests':{'x':{'steps':None}}}):
            self.assertEqual(evidence_view.report(report), report)

    def test_existing_extension_reference_is_not_overwritten(self):
        report = {'errors':{'E':'same'}, 'tests':{'CASE':{'error':'E','steps':[
            {'error':{'message':'same','group_error':'original extension',
                'cause':{'message':'same','group_error':None}}}]}}}
        self.assertEqual(evidence_view.report(report),report)

