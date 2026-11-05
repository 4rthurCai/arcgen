import unittest
from copy import deepcopy
from arcgen import bindings, contract, navigation, spec
from arcgen.requirements import Requirement, Tree


class NavigationTest(unittest.TestCase):
    def setUp(self):
        self.tree = Tree('ROOT', {'ROOT': Requirement('ROOT', 'App', '', None, children=['HOME','AUTH']),
            'HOME': Requirement('HOME', 'Home', '"Summary"(role=region)', 'ROOT'),
            'AUTH': Requirement('AUTH', 'Login', 'Click "Sign in"(role=link) in navigation opens a form '
                'containing "Email"(role=textbox) and "Password"(role=textbox).', 'ROOT')})
        self.spec = {'title':'Fixture','tables':[],'seed':[],'auth':None,'modules':[
            {'id':'shell','layout':True,'requirements':['HOME'],'pages':[
                {'component':'HomePage','route':'/','ui':{'HOME:1':'shell'}}]},
            {'id':'accounts','requirements':['AUTH'],'pages':[
                {'component':'LoginPage','route':'/login','ui':{f'AUTH:{n}':'accounts' for n in [1,2,3]}}]}]}

    def test_navigation_does_not_capture_form_or_business_region(self):
        self.assertEqual(navigation.source_ids(self.tree), {'AUTH:1'})
        navigation.normalize(self.spec, self.tree)
        self.assertEqual(self.spec['layout_ui'], ['AUTH:1'])
        for module in self.spec['modules']:
            self.assertEqual(module['pages'][0]['ui']['AUTH:1'], 'shell')
        self.assertNotIn('HOME:1', self.spec['modules'][1]['pages'][0]['ui'])
        spec.validate(self.spec, self.tree)
        bindings.autobind(self.spec,self.tree)
        self.assertEqual(self.spec['modules'][1]['pages'][0]['ui']['AUTH:1'], 'shell')

    def test_persistence_across_navigation_is_not_navigation_placement(self):
        tree=Tree('A',{'A':Requirement('A','Edit','"Save"(role=button) persists across navigation. '
            '"Confirm Delete"(role=button) removes an entry from "Item list"(role=region); '
            'the deletion survives navigation.',None)})
        self.assertEqual(navigation.source_ids(tree),set())

    def test_layout_receives_foreign_requirement_text(self):
        from arcgen.codegen import _module_context
        navigation.normalize(self.spec,self.tree)
        prompt=_module_context(self.spec,self.spec['modules'][0],self.tree,{})
        self.assertIn('Click "Sign in"',prompt)
        self.assertIn('AUTH:1',prompt)
        self.assertNotIn('- AUTH:2:',prompt)

    def test_seed_backed_static_name_is_left_to_browser(self):
        tree=Tree('A',{'A':Requirement('A','Labels','"Reminder label"(role=button)',None)})
        value={'seed':[{'table':'labels','rows':[{'name':'Reminder label'}]}], 'modules':[
            {'id':'labels','requirements':['A'],'pages':[{'component':'HomePage','ui':{'A:1':'labels'}}]}]}
        result=contract.evaluate(value,tree,[{'file':'frontend/src/pages/HomePage.tsx',
            'role':'button','names':[],'dynamic':True}])
        self.assertEqual(result['counts']['unverified'],1)
        self.assertEqual(result['problems'],{})
