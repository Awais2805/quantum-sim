"""Physical passes on the PIR (ir.Program): P5 fusion, P6 per-chunk specialise, P7 stats/execute.

    fuse(prog, costs="aer", max_qubit=5) -> Program   fusion.fuse_fops on each Stage's gates
    specialise(prog) -> Program                       Stage.ops = planner.stage_op per gate
    stats(prog) -> dict, execute(prog, psi) -> amplitudes (physical order), to_logical(prog, amps)
                                                      planner's, on the equivalent planner.Plan
"""
import dataclasses

import numpy as np

import fusion
import planner
from ir import Gate, Stage, Transition


def _to_fop(g):
    if g.kind == "named":  # matrix preset, so nothing reads FOp.inst (only Aer's 'u3' test would)
        return fusion.FOp("gate", g.name, g.qubits, _m=g.matrix())
    if g.kind == "dense":
        return fusion.FOp("unitary", "unitary", g.qubits, mat=g.data)
    return fusion.FOp("diagonal", "diagonal", g.qubits, mat=g.data)


def _fuse_stage(stage, w, costs, max_qubit):
    fops = [_to_fop(g) for g in stage.gates]
    orig = {id(f): g for f, g in zip(fops, stage.gates)}
    out = fusion.fuse_fops(list(fops), costs, "dp", max_qubit)
    if out is None:  # fewer than 2 gates
        return list(stage.gates)
    gates = []
    for f in out:
        if f.kind == "gate":
            gates.append(orig[id(f)])
            continue
        g = Gate(f.qubits, "dense" if f.kind == "unitary" else "diag", data=f.mat)
        # a product of gates that each preserve a bit preserves it
        assert all(stage.phys[q] < w for q in g.flips), "fused gate flips a chunk bit"
        gates.append(g)
    return gates


def fuse(prog, costs="aer", max_qubit=5):
    """P5: fuse each Stage's gates on their own (fusion never crosses a Transition)."""
    steps = [Stage(_fuse_stage(s, prog.w, costs, max_qubit), list(s.phys))
             if isinstance(s, Stage) else s for s in prog.steps]
    return dataclasses.replace(prog, steps=steps)


def specialise(prog):
    """P6: each gate -> planner.StageOp (window/chunk operands split by address bit < w)."""
    steps = [Stage(s.gates, s.phys, [planner.stage_op(g.matrix(), [s.phys[q] for q in g.qubits], prog.w)
                                     for g in s.gates])
             if isinstance(s, Stage) else s for s in prog.steps]
    return dataclasses.replace(prog, steps=steps)


def _to_plan(prog):
    if any(isinstance(s, Stage) and s.ops is None for s in prog.steps):
        prog = specialise(prog)
    steps = [planner.Stage(ops=s.ops, phys=list(s.phys)) if isinstance(s, Stage)
             else planner.Transition(list(s.swaps)) for s in prog.steps]
    return planner.Plan(prog.n, prog.w, steps, list(prog.final_phys), wire=prog.wire,
                        init_phys=list(prog.init_phys))


def stats(prog):
    """planner's stats, with passes counted as staged_runner moves data: a transition that swaps
    the top window bit (a = w-1) moves only c0's upper and c1's lower half chunk, half a pass."""
    st = _to_plan(prog).stats()
    st["passes"] -= 0.5 * sum(a == prog.w - 1 for s in prog.steps if isinstance(s, Transition)
                              for a, _ in s.swaps)
    return st


def execute(prog, psi):
    """Run prog on psi (logical order) chunk by chunk; amplitudes in final physical order."""
    return planner.execute(_to_plan(prog), psi) * np.exp(1j * prog.phase)


def to_logical(prog, amps):
    """Physical-order amplitudes -> the source circuit's qubit order (undoes final_phys, wire)."""
    return planner.to_logical(planner.Plan(prog.n, prog.w, [], prog.final_phys, wire=prog.wire), amps)
