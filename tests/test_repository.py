"""Repository packaging checks; no network and no third-party packages."""
from __future__ import annotations

import ast
import json
from pathlib import Path
import re
import unittest
from urllib.parse import unquote

from scripts.validate_report import check_schema_definition, load_inputs, validate_report

ROOT = Path(__file__).resolve().parents[1]


def simple_frontmatter(text: str) -> dict[str, str]:
    """Parse top-level scalars of this repository's frontmatter, not arbitrary YAML."""
    block=text.split('---',2)[1]
    result={}
    active=None
    for line in block.splitlines():
        match=re.match(r'^([a-z][a-z-]*):\s*(.*)$',line)
        if match:
            active=match[1]
            result[active]=match[2] if match[2] not in {'>-','>','|'} else ''
        elif active and line.startswith('  ') and active!='metadata':
            result[active]+=' '+line.strip()
    return {key:value.strip() for key,value in result.items()}


class RepositoryTests(unittest.TestCase):
    def test_skill_frontmatter_required_fields_and_limits(self):
        text=(ROOT/'SKILL.md').read_text(encoding='utf-8')
        self.assertTrue(text.startswith('---\n'))
        fm=simple_frontmatter(text)
        self.assertEqual(fm['name'],ROOT.name)
        self.assertRegex(fm['name'],r'^[a-z0-9]+(?:-[a-z0-9]+)*$')
        self.assertLessEqual(len(fm['name']),64)
        self.assertTrue(1<=len(fm['description'])<=1024)
        self.assertTrue(1<=len(fm['compatibility'])<=500)
        self.assertEqual(fm['license'],'MIT')

    def test_skill_under_500_lines(self):
        self.assertLess(len((ROOT/'SKILL.md').read_text().splitlines()),500)

    def test_main_skill_relative_links_exist(self):
        text=(ROOT/'SKILL.md').read_text()
        for link in re.findall(r'\]\(([^)]+)\)',text):
            if '://' not in link:
                self.assertTrue((ROOT/link.split('#')[0]).is_file(),link)

    def test_all_markdown_local_links_exist(self):
        for file in ROOT.rglob('*.md'):
            for link in re.findall(r'\]\(([^)]+)\)',file.read_text(encoding='utf-8')):
                if '://' in link or link.startswith('#'):
                    continue
                path=unquote(link.split('#')[0])
                self.assertTrue((file.parent/path).is_file(),f'{file}: {link}')

    def test_required_repository_files_present(self):
        for path in ['README.md','SKILL.md','LICENSE','ATTRIBUTION.md','.gitignore',
                     'assets/founder-profile.yaml','assets/report-template.md',
                     'assets/evidence.schema.json','assets/report.schema.json',
                     'evals/cases.yaml','evals/rubric.md','evals/fixtures/scenario-pack.json',
                     '.github/workflows/validate.yml','examples/discovery-report.md','examples/rejected-idea.md']:
            self.assertTrue((ROOT/path).is_file(),path)

    def test_local_schema_keywords_supported(self):
        for path in (ROOT/'assets').glob('*.schema.json'):
            schema=json.loads(path.read_text())
            check_schema_definition(schema)
            self.assertEqual(schema['$schema'],'https://json-schema.org/draft/2020-12/schema')

    def test_examples_are_marked_synthetic(self):
        for name in ['discovery','rejected']:
            report,evidence=load_inputs(ROOT/f'examples/{name}/report.json',ROOT/f'examples/{name}/evidence.jsonl')
            self.assertEqual(report['research_status'],'offline_fixture')
            self.assertTrue(all(rec['synthetic'] for rec in evidence))

    def test_both_examples_validate_in_test_mode_only(self):
        for name in ['discovery','rejected']:
            report,evidence=load_inputs(ROOT/f'examples/{name}/report.json',ROOT/f'examples/{name}/evidence.jsonl')
            self.assertTrue(validate_report(report,evidence,allow_synthetic=True).ok)
            self.assertFalse(validate_report(report,evidence).ok)

    def test_all_eval_scenarios_exist(self):
        pack=json.loads((ROOT/'evals/fixtures/scenario-pack.json').read_text())
        text=(ROOT/'evals/cases.yaml').read_text()
        for scenario in re.findall(r'^    scenario: (.+)$',text,re.M):
            self.assertIn(scenario,pack['scenarios'])
        self.assertTrue(pack['synthetic'])

    def test_eval_ids_unique_and_live_distinct(self):
        text=(ROOT/'evals/cases.yaml').read_text()
        ids=re.findall(r'^  - id: (.+)$',text,re.M)
        self.assertEqual(len(ids),len(set(ids)))
        self.assertEqual(sum(i.startswith('EVAL-') for i in ids),14)
        self.assertEqual(sum(i.startswith('LIVE-') for i in ids),3)

    def test_python_310_syntax(self):
        for path in list((ROOT/'scripts').glob('*.py'))+list((ROOT/'tests').glob('*.py')):
            ast.parse(path.read_text(),filename=str(path),feature_version=(3,10))

    def test_no_runtime_third_party_imports(self):
        tree=ast.parse((ROOT/'scripts/validate_report.py').read_text())
        allowed={'__future__','argparse','json','math','re','sys','dataclasses','datetime','pathlib','typing','urllib'}
        imports=set()
        for node in ast.walk(tree):
            if isinstance(node,ast.Import):
                imports.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node,ast.ImportFrom):
                imports.add((node.module or '').split('.')[0])
        self.assertTrue(imports<=allowed,imports-allowed)

    def test_one_month_bound_is_in_schema(self):
        schema=json.loads((ROOT/'assets/report.schema.json').read_text())
        founder=schema['properties']['founder']['properties']
        self.assertEqual(founder['development_weeks']['maximum'],4)
        self.assertEqual(founder['max_calendar_days']['maximum'],31)

    def test_personal_outputs_ignored(self):
        text=(ROOT/'.gitignore').read_text()
        for pattern in ['research/','runs/','private/','.env','__pycache__/']:
            self.assertIn(pattern,text)

    def test_ci_does_not_require_secrets(self):
        text=(ROOT/'.github/workflows/validate.yml').read_text()
        self.assertNotIn('secrets.',text)
        self.assertNotIn('pull_request_target',text)
        self.assertIn('contents: read',text)
        self.assertIn("'3.10'",text)


if __name__=='__main__':
    unittest.main()
