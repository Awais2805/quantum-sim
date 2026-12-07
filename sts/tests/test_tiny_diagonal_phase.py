"""Regression for QFT controlled phases below the old 1e-12 classifier tolerance."""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from backends.qplan import DIAG, SCALAR, _block  # noqa: E402
from planner import stage_op  # noqa: E402


class TinyDiagonalPhaseTests(unittest.TestCase):
    def test_sub_tolerance_qft_phase_is_preserved(self):
        theta = 2 * np.pi / (2 ** 43)
        matrix = np.diag([1 + 0j, np.exp(1j * theta)])

        op = stage_op(matrix, [0], w=1)
        self.assertIsNotNone(op.blocks[()])

        encoded = _block(op.blocks[()])
        self.assertEqual(encoded[0], DIAG)
        np.testing.assert_array_equal(np.frombuffer(encoded[1:], dtype="<c16"), np.diag(matrix))

    def test_exact_scalar_block_keeps_scalar_encoding(self):
        scalar = np.exp(0.375j) * np.eye(2)
        self.assertEqual(_block(scalar)[0], SCALAR)


if __name__ == "__main__":
    unittest.main()
