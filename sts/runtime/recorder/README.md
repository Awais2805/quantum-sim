# QuEST API recorder (front end F3)

Turns an unmodified QuEST v4.2.0 C/C++ program into a `.qops` v1 file. Link the program against
`libquest_recorder.a` instead of libQuEST. Each supported gate call appends one op, and nothing is
simulated. The file goes to `$QOPS_OUT` at `destroyQureg`, `finalizeQuESTEnv` or normal exit, whichever
comes first. Byte layout and opcodes match `qops.write_qops`, so `qops.read_qops` decodes it. OpenQASM is
not involved.

```
../build_quest.sh                 # once: makes the configured QuEST header (config.h) this build uses
./build_recorder.sh               # -> build/libquest_recorder.a, build/qft
QOPS_OUT=qft8.qops build/qft 8    # record examples/qft.c at n = 8
cc prog.c $(./build_recorder.sh --cflags) build/libquest_recorder.a -lstdc++ -lm -o prog   # any program
```

Test: `cd sts && ../qiskit-lab/.venv/bin/python tests/test_recorder.py`.

## Supported calls

| QuEST call | `.qops` op | qubits |
|---|---|---|
| `applyHadamard`, `applyPauliX/Y/Z`, `applyS`, `applyT` | H, X, Y, Z, S, T | `[target]` |
| `applyPhaseShift`, `applyRotateX/Y/Z` | PHASE, RX, RY, RZ (1 param) | `[target]` |
| `applyControlledPauliX/Y/Z` | CX, CY, CZ | `[control, target]` |
| `applyControlledRotateX/Y/Z` | CRX, CRY, CRZ (1 param) | `[control, target]` |
| `applyTwoQubitPhaseShift` (v4.2.0 has no `applyControlledPhaseShift`) | CP (1 param) | `[target1, target2]` |
| `applySwap` | SWAP | `[qubit1, qubit2]` |
| `applyCompMatr1/2`, `applyCompMatr` (int* and C++ vector targets) | DENSE, row-major | targets in call order |
| `applyDiagMatr1/2`, `applyDiagMatr` (int* and C++ vector targets) | DIAG | targets in call order |

Lifecycle and helpers: `initQuESTEnv`, `finalizeQuESTEnv`, `createQureg`, `createCustomQureg` (state
vectors only; the deployment flags are ignored), `destroyQureg`, `initZeroState`, `initPlusState`,
`createCompMatr`, `createDiagMatr`, `setCompMatr`, `setDiagMatr`, `syncCompMatr`, `syncDiagMatr`,
`destroyCompMatr`, `destroyDiagMatr`, `getCompMatr1/2`, `getDiagMatr1/2`, `getInline*`, `setInline*` and
`createInline*`, in both their C and C++ forms.

Qubit order: `quest_runner.cpp` passes `.qops` qubits to QuEST unchanged, so the recorder stores QuEST's
arguments unchanged. For DENSE and DIAG, `targets[0]` is the least significant bit of the matrix index,
which is QuEST's and Qiskit's convention.

## Behaviour and limits

- **Unsupported calls are link errors**, for example
  `undefined reference to `calcProbOfQubitOutcome'`. That covers measurement, `calc*`, decoherence,
  multi-controlled gates, Pauli gadgets, reporting and the rest.
- The exception is the six functions that QuEST's `wrappers.h` defines inside every C file that includes
  `quest.h` (`calcInnerProduct`, `calcExpecNonHermitian*` (3), `getQuregAmp`, `getDensityQuregAmp`).
  They always link, so in C they stop the program **when called**, exit 1 and write no file:
  `quest-recorder: getQuregAmp: needs the state: not supported by the recorder`.
- One Qureg per program, state vector only. A second `createQureg` exits 1.
- The recorded circuit is applied to |0…0⟩. `initZeroState` before the first gate is a no-op.
  `initPlusState` before the first gate records H on every qubit. Re-initialising after a gate exits 1.
- `QOPS_OUT` must be set before `initQuESTEnv`, which checks for it.
- Qubit indices are range-checked and checked for distinctness. Matrices are not checked for
  unitarity. Real QuEST does check unitarity.
- `FLOAT_PRECISION` must be 2 (double), because `.qops` stores f64. A static_assert enforces this.
