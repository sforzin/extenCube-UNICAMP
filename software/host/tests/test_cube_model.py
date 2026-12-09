"""Valida o modelo do cubo (cube_model.py) contra o robô e contra o Kociemba.

1) Os embaralhamentos T0–T4 de calibration.md devem gerar exatamente os
   estados que o robô leu na bancada (48/48).
2) Embaralhamentos aleatórios: o Kociemba resolve o estado do modelo, e a
   solução aplicada ao modelo deixa o cubo resolvido.
3) Ida e volta: to_state -> set_state preserva o estado; inverso desfaz.
Rode de dentro de host/:  python -m tests.test_cube_model
"""
import random

import kociemba

from cube_model import CubeModel, from_letters, inverse_move, random_scramble, to_letters
from solver.base import state_to_cube_string

T = [  # (scramble, enviado ao robô, estado esperado)
    ("R U R D L U", "JAJDGA",
     "OBBWRYYG GOOBBGGR RRWBOOGW RYYYWWOG WRBGYOBB WOGYYRRW"),
    ("F R U' B D' L2", "MJBPEI",
     "BRROOWRR GGBYWBBR YOYYYRWW RBOOOYWW YGGGGBBY WWRGOOGB"),
    ("R2 D F' U L' B2 R'", "LDNAHRK",
     "WWGRRYGG BBOGYYGB ORYWYGWY ROROOWWB BWWBGOBR YRRGOOBY"),
    ("U F2 L' D R B' U2 F L D2", "AOHDJQCMGF",
     "WYRGGOBR RRBWOBGG OYYWRWYG OBWOGRYB OYYOGRBB WGBYRWWO"),
    ("B L U' R2 F D' B2 U R' L", "PGBLMERAKG",
     "GRYYYYGG OOBBWBWO ORGGGGOO BWRWRWOG RRWWWYBB RBYYYRBO"),
]

for i, (scr, letters, expected) in enumerate(T):
    moves = scr.split()
    assert to_letters(moves) == letters, (to_letters(moves), letters)
    assert from_letters(letters) == moves
    cube = CubeModel()
    cube.apply_all(moves)
    got = " ".join("".join(f) for f in cube.to_state())
    assert got == expected, f"T{i}\n got {got}\n exp {expected}"
    cube.apply_all(inverse_move(m) for m in reversed(moves))
    assert cube.is_solved()
print("[ok] T0–T4 batem com os estados lidos pelo robô e são reversíveis")

rng = random.Random(7)
for _ in range(30):
    cube = CubeModel()
    cube.apply_all(random_scramble(25, rng))
    state = cube.to_state()
    copy = CubeModel(); copy.set_state(state)
    assert copy.to_state() == state
    sol = kociemba.solve(state_to_cube_string(state)).split()
    cube.apply_all(sol)
    assert cube.is_solved(), sol
print("[ok] 30 embaralhamentos aleatórios: Kociemba resolve o estado do modelo")
print("\n[SUCESSO] modelo do cubo validado.")
