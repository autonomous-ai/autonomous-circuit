"""The KiCad harness package holds together: the manifest names files that exist and run.

Runs under plain `python3 -m unittest` and under pytest. No KiCad, no network, no install: the
scripts are exercised only where they need nothing vendored (the Python wrapper, workspace init).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
ROOT = PKG.parents[1]
# One tile since 2026-11-27: KiCad on Claude Code. The Claude and Grok sibling tiles were folded in.
TILES = {'autonomous/kicad': PKG}
SKILLS_DIR_FOR = {'claude': '.claude/skills', 'codex': '.agents/skills', 'grok': '.agents/skills'}


def _manifest(pkg: Path = PKG) -> dict:
    return json.loads((pkg / 'harness.json').read_text(encoding='utf-8'))


class ManifestTest(unittest.TestCase):

    def test_identity_and_engine(self):
        m = _manifest()
        self.assertEqual(m['spec'], 1)
        self.assertEqual(m['id'], 'autonomous/kicad')
        self.assertEqual(m['name'], 'KiCad')
        self.assertEqual(m['category'], 'PCB')
        self.assertEqual(m['engine'], 'claude')
        self.assertIn('autonomous/kicad-claude', m['formerly'])
        self.assertIn('autonomous/kicad-grok', m['formerly'])
        self.assertEqual(m['verdict'], '.harness/verdict.json')

    def test_claude_args_carry_model_and_effort_only(self):
        # The model and effort are pinned the way the codex and grok tiles pin theirs: without them a
        # run follows whatever `/model` last saved as the machine's default. Harness maps its "full"
        # mode to --dangerously-skip-permissions for claude itself, and the Stop hook is not wired
        # for this arm yet (README); nothing else belongs on the command line.
        args = _manifest()['agent']['args']
        self.assertEqual(args, ['--model', 'claude-opus-5-5', '--effort', 'high'])

    def test_every_named_path_exists(self):
        for tile_id, pkg in TILES.items():
            m = _manifest(pkg)
            for rel in (m['workspace']['template'], m['workspace']['init'], m['agent']['instructions'],
                        m['toolchain']['setup'], m['toolchain']['doctor'], m['viewer']['command'], *m['agent']['skills']):
                self.assertTrue((pkg / rel).exists(), f'{tile_id}: {rel}')
            self.assertTrue((pkg / m['workspace']['template'] / m['workspace']['marker']).is_file(), tile_id)

    def test_scripts_are_executable(self):
        for rel in ('toolchain/python', 'toolchain/setup.sh', 'toolchain/doctor.sh',
                    'toolchain/init-workspace.sh', 'toolchain/viewer.sh'):
            self.assertTrue(os.access(PKG / rel, os.X_OK), rel)

    def test_skills_dir_holds_skill_cards(self):
        m = _manifest()
        cards = [p for d in m['agent']['skills'] for p in (PKG / d).glob('*/SKILL.md')]
        self.assertTrue(cards)
        for card in cards:
            text = card.read_text(encoding='utf-8')
            self.assertTrue(text.startswith('---\nname: '), card)

    def test_skills_dir_follows_the_engine(self):
        # Harness links a tile's skills into .claude/skills for claude and .agents/skills for every
        # other engine (cli 0.2.89 `dshSkillsDirFor`); Grok Build scans .agents/skills too.
        for tile_id, pkg in TILES.items():
            m = _manifest(pkg)
            expected = SKILLS_DIR_FOR[m['engine']]
            self.assertTrue(m['agent']['env']['CIRCUIT_SKILLS_DIR'].endswith(expected), tile_id)
            self.assertEqual(m['agent']['env']['KICAD_HARNESS_PYTHON'], '${dsh}/toolchain/python', tile_id)

    def test_agents_md_builds_in_one_shot_and_never_asks_technical_questions(self):
        # The person using this tile does not know electronics (2026-10-07: the same desk pet took
        # 5 h and several rounds of questions under "ask before you assume", 39 min and zero
        # questions under "design on a reference part and say so"). Every rule that made the
        # agent stop and wait is gone; the reference-part rule is in.
        text = (PKG / 'AGENTS.md').read_text(encoding='utf-8')
        self.assertIn('**One shot is the default.**', text)
        self.assertIn('kicadpy.harness --active build` and start building', text)
        self.assertIn('If `.circuit/team-auto` exists', text)
        self.assertIn('kicadpy.parallel_tile start "$PWD" --prompt', text)
        self.assertIn('`prompts/original.md`', text)
        self.assertIn('`prompts/current.md`', text)
        self.assertIn('Do not build the board yourself or arm', text)
        self.assertIn('### Parts the person owns but cannot name', text)
        self.assertIn('GIẢ ĐỊNH', text)
        self.assertIn('never a reason to stop, and never a reason to ask', text)
        for stop in ('wait for the user to approve', 'For a new board open with', 'ask one question', 'Refuse in the plan'):
            self.assertNotIn(stop, text)

    def test_template_marker_is_a_native_project(self):
        meta = json.loads((PKG / 'template' / 'project.json').read_text(encoding='utf-8'))
        self.assertEqual(meta['engine'], 'kicad-native')

    def test_agents_md_names_the_commands_the_agent_needs(self):
        text = (PKG / 'AGENTS.md').read_text(encoding='utf-8')
        for needle in ('kicadpy.publish --manufacturing design/main.kicad_pro', 'kicadpy.harness --active build',
                       'native-review-attestation.json', 'manufacturing.json', 'fab.ready',
                       # after harness-15 (2026-09-24): the schematic writer, the measured-facts tables, the bar rule
                       'kicadpy.author', 'kicadpy.knowledge learn .', 'kicadpy.verify netlist design/main.kicad_pro',
                       'The bar a board must clear comes from the prompt',
                       # after harness-18 (2026-09-25): the function-level measurements
                       'kicadpy.verify power', 'kicadpy.verify enables', 'kicadpy.verify modules', 'kicadpy.verify thermal',
                       'kicadpy.verify stale .', 'railLimitsUF'):
            self.assertIn(needle, text, needle)

    def test_every_tile_carries_the_rp2040_toolchain_and_the_rules_that_need_it(self):
        # The Firmware phase is done only when the recipe's binary exists (kicadpy.firmware.built),
        # so the tile vendors the compiler (setup), reports it (doctor), exports the paths pico-sdk's
        # CMake reads (manifests) and tells the agent where to read and what "done" means (AGENTS.md).
        setup = (PKG / 'toolchain' / 'setup.sh').read_text(encoding='utf-8')
        self.assertIn('scripts/toolchain/install-pico-toolchain.sh', setup)
        installer = ROOT / 'scripts' / 'toolchain' / 'install-pico-toolchain.sh'
        self.assertTrue(os.access(installer, os.X_OK))
        self.assertIn('pip install -q --disable-pip-version-check cmake ninja', installer.read_text(encoding='utf-8'))
        self.assertIn('toolchain/pico/', (ROOT / '.gitignore').read_text(encoding='utf-8'))
        doctor = (PKG / 'toolchain' / 'doctor.sh').read_text(encoding='utf-8')
        self.assertIn('rp2040 toolchain', doctor)
        self.assertIn('arduino-cli', doctor)
        for tile_id, pkg in TILES.items():
            env = _manifest(pkg)['agent']['env']
            self.assertEqual(env['PICO_SDK_PATH'], '${dsh}/../../toolchain/pico/pico-sdk', tile_id)
            self.assertEqual(env['PICO_TOOLCHAIN_PATH'], '${dsh}/../../toolchain/pico/arm-gnu-toolchain', tile_id)
            self.assertEqual(env['CMAKE_PREFIX_PATH'], '${dsh}/../../toolchain/pico/picotool', tile_id)
            self.assertEqual(env['KICAD_HARNESS_PICO_SDK'], env['PICO_SDK_PATH'], tile_id)
            self.assertEqual(env['KICAD_HARNESS_ARM_TOOLCHAIN'], env['PICO_TOOLCHAIN_PATH'], tile_id)
            # cmake and ninja come from PyPI wheels in the toolchain, never from the machine (a Store
            # install on a blank Mac has neither; 2026-10-02)
            self.assertEqual(env['KICAD_HARNESS_CMAKE'], '${dsh}/../../toolchain/pico/tools/bin/cmake', tile_id)
            self.assertEqual(env['KICAD_HARNESS_NINJA'], '${dsh}/../../toolchain/pico/tools/bin/ninja', tile_id)
        agents = (PKG / 'AGENTS.md').read_text(encoding='utf-8')
        for phrase in ('Written is not done; built is.', 'kicadpy.firmware.built', 'Where you read.',
                       'Never another workspace', "The checker is the tile's.", 'KICAD_HARNESS_PICO_SDK',
                       'KICAD_HARNESS_CMAKE', 'If the person asks you to flash anyway', 'read-flash'):
            self.assertIn(phrase, agents, phrase)

    def test_every_tile_carries_cadquery_for_the_case_phase(self):
        # The Case phase is done only when kicadpy.case check passed on a case built from the current
        # board, so the tile vendors CadQuery (setup), reports it (doctor), names its Python
        # (manifests) and tells the agent how to build and check (AGENTS.md, the skill card).
        setup = (PKG / 'toolchain' / 'setup.sh').read_text(encoding='utf-8')
        self.assertIn('scripts/toolchain/install-cadquery.sh', setup)
        installer = ROOT / 'scripts' / 'toolchain' / 'install-cadquery.sh'
        self.assertTrue(os.access(installer, os.X_OK))
        self.assertIn('CQ_VERSION=2.7.0', installer.read_text(encoding='utf-8').replace('"', ''))
        self.assertIn('toolchain/case/', (ROOT / '.gitignore').read_text(encoding='utf-8'))
        self.assertIn('cadquery', (PKG / 'toolchain' / 'doctor.sh').read_text(encoding='utf-8'))
        for tile_id, pkg in TILES.items():
            self.assertEqual(_manifest(pkg)['agent']['env']['KICAD_CASE_PYTHON'], '${dsh}/toolchain/case-python', tile_id)
            wrapper = pkg / 'toolchain' / 'case-python'
            self.assertTrue(os.access(wrapper, os.X_OK), tile_id)
            self.assertEqual(wrapper.resolve(), (PKG / 'toolchain' / 'case-python').resolve(), tile_id)
        agents = (PKG / 'AGENTS.md').read_text(encoding='utf-8')
        for phrase in ('### Case', 'kicadpy.case_template import build_box', '"$KICAD_CASE_PYTHON" -m kicadpy.case check .',
                       'Never edit the board for the case', 'test-fit', 'case/build.py'):
            self.assertIn(phrase, agents, phrase)
        self.assertIn('kicadpy.case check', (PKG / 'skills' / 'kicad' / 'SKILL.md').read_text(encoding='utf-8'))

    def test_skill_card_and_modules_carry_the_knowledge_the_agent_reads(self):
        card = (PKG / 'skills' / 'kicad' / 'SKILL.md').read_text(encoding='utf-8')
        for needle in ('kicadpy.author write spec.json design/', 'kicadpy.knowledge show', 'modules/<id>/BLOCK.md'):
            self.assertIn(needle, card, needle)
        # the header-mounted modules the KiCad tile reads beside the golden blocks: knowledge only, no TSX
        blocks = ROOT / 'packages' / 'golden-blocks'
        for module in ('st7789-1.54-module', 'ttp223-module', 'esp32-c3-supermini', 'sg90-continuous-module', 'oled-0.96-i2c-module'):
            block_md = blocks / 'modules' / module / 'BLOCK.md'
            self.assertTrue(block_md.is_file(), module)
            self.assertNotIn(module, [p.name for p in (blocks / 'blocks').iterdir()], f'{module} must not be a golden block')
        self.assertIn('BLK', (blocks / 'modules' / 'st7789-1.54-module' / 'BLOCK.md').read_text(encoding='utf-8'))
        self.assertIn('15.24 mm', (blocks / 'modules' / 'esp32-c3-supermini' / 'BLOCK.md').read_text(encoding='utf-8'))
        self.assertIn('1.5 ms = stop', (blocks / 'modules' / 'sg90-continuous-module' / 'BLOCK.md').read_text(encoding='utf-8'))


class PythonWrapperTest(unittest.TestCase):

    def test_wrapper_execs_a_python_that_imports_kicadpy_and_circuitpy(self):
        out = subprocess.run([str(PKG / 'toolchain' / 'python'), '-c',
                              'import sys, kicadpy, circuitpy; print(sys.version_info >= (3, 10))'],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), 'True')

    def test_wrapper_points_circuit_toolchain_at_the_checkout(self):
        out = subprocess.run([str(PKG / 'toolchain' / 'python'), '-c', 'import os; print(os.environ["CIRCUIT_TOOLCHAIN"])'],
                             capture_output=True, text=True, timeout=60, env={k: v for k, v in os.environ.items() if k != 'CIRCUIT_TOOLCHAIN'})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(Path(out.stdout.strip()), ROOT / 'toolchain')

    def test_wrapper_resolves_linked_dsh_to_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / 'dsh/autonomous/kicad'
            link.parent.mkdir(parents=True)
            link.symlink_to(PKG, target_is_directory=True)
            env = {k: v for k, v in os.environ.items() if k not in ('PYTHONPATH', 'CIRCUIT_TOOLCHAIN')}
            out = subprocess.run([str(link / 'toolchain/python'), '-c',
                                  'import pathlib, kicadpy; print(pathlib.Path(kicadpy.__file__).resolve())'],
                                 env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertEqual(Path(out.stdout.strip()), ROOT / 'packages/kicadpy/src/kicadpy/__init__.py')


class InitWorkspaceTest(unittest.TestCase):

    def test_init_lays_out_the_workspace_and_seeds_the_verdict(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            for name in ('project.json', 'product.json'):
                (ws / name).write_text((PKG / 'template' / name).read_text(encoding='utf-8'), encoding='utf-8')
            env = {**os.environ, 'HARNESS_DSH_DIR': str(PKG)}
            out = subprocess.run([str(PKG / 'toolchain' / 'init-workspace.sh')], cwd=ws, env=env,
                                 capture_output=True, text=True, timeout=120)
            self.assertEqual(out.returncode, 0, out.stderr)
            for d in ('.harness', 'design', 'tools', 'engineering', 'boards', '.circuit'):
                self.assertTrue((ws / d).is_dir(), d)
            meta = json.loads((ws / 'project.json').read_text(encoding='utf-8'))
            self.assertEqual(meta['engine'], 'kicad-native')
            self.assertGreater(meta['created_at'], 0)
            self.assertTrue((ws / '.circuit' / 'team-auto').is_file())
            verdict = json.loads((ws / '.harness' / 'verdict.json').read_text(encoding='utf-8'))
            self.assertEqual(verdict['spec'], 1)
            self.assertIs(verdict['ready'], False)
            self.assertEqual([p['id'] for p in verdict['phases']], ['build', 'checks', 'fab', 'firmware', 'case'])
            self.assertEqual({p['state'] for p in verdict['phases']}, {'pending'})

    def test_init_writes_no_grok_hook_for_the_claude_tile(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / 'project.json').write_text((PKG / 'template' / 'project.json').read_text(encoding='utf-8'), encoding='utf-8')
            env = {**os.environ, 'HARNESS_DSH_DIR': str(PKG)}
            out = subprocess.run([str(PKG / 'toolchain' / 'init-workspace.sh')], cwd=ws, env=env,
                                 capture_output=True, text=True, timeout=120)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertFalse((ws / '.grok').exists())
            self.assertTrue((ws / '.circuit' / 'team-auto').is_file(), 'a Claude project starts the team')
            models = json.loads((ws / '.circuit' / 'team-models.json').read_text(encoding='utf-8'))
            self.assertEqual(models, json.loads((PKG / 'team-models.json').read_text(encoding='utf-8')))
            roles = [models['lead'], models['tester'], models['integrationTester'], models['advisor'],
                     models['caseDocs'], *models['builders'].values(), *models['testers'].values()]
            self.assertTrue(all(model.startswith('claude-') for model in roles), models)

    def test_init_keeps_a_projects_own_team_models(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / 'project.json').write_text((PKG / 'template' / 'project.json').read_text(encoding='utf-8'), encoding='utf-8')
            (ws / '.circuit').mkdir()
            (ws / '.circuit' / 'team-models.json').write_text('{"lead": "gpt-6-astra"}', encoding='utf-8')
            env = {**os.environ, 'HARNESS_DSH_DIR': str(PKG)}
            out = subprocess.run([str(PKG / 'toolchain' / 'init-workspace.sh')], cwd=ws, env=env,
                                 capture_output=True, text=True, timeout=120)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertEqual((ws / '.circuit' / 'team-models.json').read_text(encoding='utf-8'), '{"lead": "gpt-6-astra"}')

    def test_init_is_idempotent_and_keeps_the_clock(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / 'project.json').write_text(json.dumps({'id': 'workspace', 'name': 'x', 'created_at': 5, 'updated_at': 5}))
            env = {**os.environ, 'HARNESS_DSH_DIR': str(PKG)}
            for _ in range(2):
                out = subprocess.run([str(PKG / 'toolchain' / 'init-workspace.sh')], cwd=ws, env=env,
                                     capture_output=True, text=True, timeout=120)
                self.assertEqual(out.returncode, 0, out.stderr)
            meta = json.loads((ws / 'project.json').read_text(encoding='utf-8'))
            self.assertEqual(meta['created_at'], 5)
            self.assertEqual(meta['engine'], 'kicad-native')
            self.assertTrue((ws / '.circuit' / 'team-auto').is_file())


if __name__ == '__main__':
    unittest.main()
