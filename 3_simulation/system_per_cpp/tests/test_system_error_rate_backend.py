"""Small safety/semantic tests of the backend (as-run tests of the research workspace).

Repository adaptation: the one test that called `prepare_backend` on the full simulator tree now runs on the
throw-away copy of cesim_min with a fake Vivado directory (tests/_fixture.py); everything else is unchanged.
Full receiver clean smoke (XSim) is separate evidence and is not run here.
"""
import re
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _fixture as fx

backend = fx.backend


class BackendTests(unittest.TestCase):
    def test_runtime_mode_reaches_exact_dpi_call(self):
        original = (backend.RTL / "ce_core_dpi.sv").read_text(encoding="utf-8-sig")
        adapted = backend._runtime_mode(original)
        self.assertIn('g_o, experiment_mode);', adapted)
        self.assertNotIn('g_o, MODE);', adapted)
        self.assertIn('experiment_mode != 0 && experiment_mode != 1 && experiment_mode != 3', adapted)
        self.assertEqual(original.count('ce_core_dpi_run'), adapted.count('ce_core_dpi_run'))
        with self.assertRaises(ValueError):
            backend._runtime_mode(adapted)

    def test_trial_reset_does_not_rewind_stimulus_or_counters(self):
        original = (backend.RTL / "dot11_tb.v").read_text(encoding="utf-8-sig")
        adapted, removed = backend._instrument_tb(original)
        # All assignments to sample-reader state are unchanged. Only receiver ports
        # see optional trial reset; file parsing and global testbench reset do not.
        for signal in ('iq_count', 'file_open_trigger', 'run_out_of_iq_sample', 'sample_in', 'reset'):
            assignment = rf'(?m)^\s*{signal}\s*(?:<=|=(?!=))[^;]*;'
            self.assertEqual(re.findall(assignment, original), re.findall(assignment, adapted))
        self.assertIn('.reset(reset | receiver_rst | backend_trial_reset)', adapted)
        self.assertIn('.reset_without_watchdog(reset | backend_trial_reset)', adapted)
        self.assertIn('.rstn(~(reset | backend_trial_reset))', adapted)
        self.assertIn('backend_packet_stride > 0 ?', adapted)
        self.assertIn('"data_byte_out.txt"', adapted)
        self.assertIn('state == S_DECODE_DATA && dot11_inst.byte_out_strobe', adapted)
        self.assertIn('dot11_inst.byte_count, dot11_inst.byte_out', adapted)
        self.assertIn('dot11_inst.pkt_ht, dot11_inst.pkt_rate', adapted)
        self.assertIn('raw.txt', removed)
        self.assertNotRegex(adapted, r'\$fwrite\(raw_fd,')
        self.assertEqual(original.count('$fscanf('), adapted.count('$fscanf('))

    def test_reject_invalid_mode_and_reset_before_touching_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'must_not_be_created'
            for kwargs in ({'mode': 2}, {'mode': 0, 'packet_stride_samples': 19},
                           {'mode': 0, 'packet_stride_samples': 120.5},
                           {'mode': 0, 'packet_stride_samples': True}):
                with self.assertRaises(ValueError):
                    backend.run_case(path, stimulus='does_not_exist', case_name='case', **kwargs)
                self.assertFalse(path.exists())

    def test_active_worker_lock_cannot_be_stolen(self):
        with tempfile.TemporaryDirectory() as temporary:
            with backend._lock(temporary):
                with self.assertRaises(FileExistsError):
                    with backend._lock(temporary):
                        self.fail('lock stolen')
                self.assertTrue((Path(temporary) / 'backend.lock').is_file())
            self.assertFalse((Path(temporary) / 'backend.lock').exists())

    def test_compile_failure_keeps_evidence_and_allows_new_attempt(self):
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary)
            manifest = dict(status='prepared', sources=[], dpi=str(out), work=str(out))
            (out / 'backend.json').write_text(json.dumps(manifest))
            with patch.object(backend, '_execute', side_effect=RuntimeError('synthetic compile failure')):
                for attempt in (1, 2):
                    with self.assertRaisesRegex(RuntimeError, 'synthetic compile failure'):
                        backend.compile_backend(out)
                    saved = json.loads((out / 'backend.json').read_text())
                    self.assertEqual(saved['compilation']['attempt'], attempt)
                    self.assertEqual(saved['compilation']['status'], 'failed')
            self.assertTrue((out / 'compile').is_dir())
            self.assertTrue((out / 'compile_attempt_2').is_dir())

    def test_original_snapshot_really_bypasses_cpp_without_changing_native_logic(self):
        with fx.dry_environment() as env:
            temporary = env.tmp
            manifest = backend.prepare_backend(Path(temporary) / 'original', vivado=env.vivado,
                                               estimator='original_openwifi')
            private = Path(manifest['run_dir']) / 'source/verilog'
            defines = (private / 'cosim_defs.v').read_text()
            self.assertIn('`define CE_EN_VAL 0', defines)
            self.assertIn('`define CE_HT_KEEP_VAL 0', defines)
            self.assertNotIn('`define CE_NN_ON', defines)
            for filename in ('chan_est_orig.v', 'chan_est_nn.v', 'calc_mean.v', 'equalizer.v'):
                self.assertEqual(backend.sha(backend.RTL / filename), backend.sha(private / filename))
            tb = (private / 'dot11_tb.v').read_text(encoding='utf-8')
            self.assertIn('.force_ht_smoothing(1\'b1)', tb)
            self.assertIn('.disable_all_smoothing(1\'b0)', tb)
            self.assertIn('SYSTEM_ORIGINAL_HT_LTF_COMPLETE', tb)
            self.assertFalse(manifest['weights_used'])
            self.assertFalse(manifest['weights']['used'])
            self.assertIsNone(manifest['weights']['compiled_snapshot'])
            self.assertFalse(manifest['configuration']['dpi_linked'])
            self.assertNotIn('-sv_lib', manifest['commands']['xelab'])
            self.assertNotIn('-sv_root', manifest['commands']['xelab'])
            self.assertEqual(set(manifest['not_applicable_dumps']), set(backend.CPP_ONLY_DUMPS))
            self.assertFalse(set(manifest['required_dumps']) & set(backend.CPP_ONLY_DUMPS))

    def test_original_compilation_never_invokes_cpp_compiler_or_dpi_linker(self):
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary)
            manifest = dict(status='prepared', sources=[], dpi=str(out), work=str(out),
                            estimator='original_openwifi', commands=dict(xvlog=[], xvhdl=[], xelab=[]))
            (out / 'backend.json').write_text(json.dumps(manifest))
            invoked = []
            def execute(run_dir, cwd, log_dir, name, tool, args, timeout):
                invoked.append(tool)
                if tool == 'xelab':
                    (out / 'elaborate.log').write_text('Built simulation snapshot system_error_rate_behav')
                return dict(wall_seconds=0)
            with patch.object(backend, '_execute', side_effect=execute):
                result = backend.compile_backend(out)
            self.assertEqual(invoked, ['xvlog', 'xvhdl', 'xelab'])
            self.assertFalse(result['dpi_linked'])
            self.assertIsNone(result['dpi_sha256'])

    def test_original_mode_cannot_be_run_on_cpp_snapshot_or_vice_versa(self):
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary)
            stimulus = out / 'input.txt'
            stimulus.write_text('0 0\n')
            for estimator, wrong_mode in [('cpp', -1), ('original_openwifi', 0),
                                          ('original_openwifi', 1), ('original_openwifi', 3)]:
                (out / 'backend.json').write_text(json.dumps(dict(status='compiled', estimator=estimator)))
                with self.assertRaisesRegex(ValueError, 'requires an original_openwifi snapshot'):
                    backend.run_case(out, stimulus=stimulus, case_name='bad', mode=wrong_mode)
                self.assertFalse((out / 'cases').exists())


if __name__ == '__main__':
    unittest.main()
