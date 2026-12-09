"""Modelo do cubo 3x3 por peças (cubies), na convenção do robô.

Eixos: x para a direita (R), y para cima (U), z para a frente (F). Cada uma
das 26 peças tem uma posição inteira em {-1, 0, 1}^3 e um adesivo por face
externa, indexado pela normal. Um movimento gira a camada da face 90° no
sentido horário visto de fora da face (o "N" da notação), que é uma rotação de
-90° em torno da normal externa.

O mesmo modelo serve para:
  - converter de/para o estado do contrato (state[face][pos], cube_state.md);
  - aplicar movimentos em notação de cubo (U, U', U2, ...) e no alfabeto do
    robô ('A'..'R', move_alphabet.md);
  - animar o cubo 3D da interface (as normais e posições giram juntas).

Validado contra o modelo por permutação de adesivos usado nos testes T0–T4
(tests/test_cube_model.py).
"""

import random

from solver.base import MOVE_TABLE

FACES = "URFDLB"
FACE_COLOR = {"U": "W", "R": "R", "F": "G", "D": "Y", "L": "O", "B": "B"}

# face -> (eixo, camada, normal externa)
FACE_AXIS = {
    "U": (1, 1, (0, 1, 0)), "D": (1, -1, (0, -1, 0)),
    "R": (0, 1, (1, 0, 0)), "L": (0, -1, (-1, 0, 0)),
    "F": (2, 1, (0, 0, 1)), "B": (2, -1, (0, 0, -1)),
}

# Posição horária do contrato (0..7) -> índice na grade 3x3 linha a linha.
CW_TO_GRID = [0, 1, 2, 5, 8, 7, 6, 3]

LETTER_TO_MOVE = {v: k for k, v in MOVE_TABLE.items()}
ALL_MOVES = [f + s for f in "URFDLB" for s in ("", "'", "2")]


def facelet_coord(face, r, c):
    """(posição da peça, normal) do adesivo na linha r, coluna c da face.

    A grade de cada face é a do Kociemba: U vista de cima com B no topo,
    D vista de baixo com F no topo, laterais vistas de fora com U no topo.
    """
    a, b = c - 1, 1 - r
    if face == "U":
        return (c - 1, 1, r - 1), (0, 1, 0)
    if face == "D":
        return (c - 1, -1, 1 - r), (0, -1, 0)
    if face == "F":
        return (a, b, 1), (0, 0, 1)
    if face == "B":
        return (-a, b, -1), (0, 0, -1)
    if face == "R":
        return (1, b, -a), (1, 0, 0)
    if face == "L":
        return (-1, b, a), (-1, 0, 0)
    raise ValueError(face)


def quarter_matrix(normal, quarters):
    """Matriz inteira da rotação de quarters*(-90°) em torno de ``normal``."""
    def rot(v):  # -90° em torno de n: v -> v x n ... (regra da mão direita)
        n = normal
        cross = (v[1] * n[2] - v[2] * n[1], v[2] * n[0] - v[0] * n[2], v[0] * n[1] - v[1] * n[0])
        dot = v[0] * n[0] + v[1] * n[1] + v[2] * n[2]
        # Rodrigues com θ = -90°: v' = -(n x v) + n (n·v) = (v x n) + n(n·v)
        return tuple(cross[i] + n[i] * dot for i in range(3))
    cols = []
    for e in ((1, 0, 0), (0, 1, 0), (0, 0, 1)):
        v = e
        for _ in range(quarters % 4):
            v = rot(v)
        cols.append(v)
    return [[cols[j][i] for j in range(3)] for i in range(3)]


def mat_vec(m, v):
    return tuple(m[i][0] * v[0] + m[i][1] * v[1] + m[i][2] * v[2] for i in range(3))


def parse_move(move):
    """'U' -> ('U', 1); "U'" -> ('U', 3); 'U2' -> ('U', 2).

    Só notação de cubo: as letras do robô ('A'..'R') incluem D, F, L, R e B,
    que seriam ambíguas aqui. Para elas, use from_letters().
    """
    move = move.strip()
    face, suffix = move[:1].upper(), move[1:]
    if face not in FACE_AXIS or suffix not in ("", "'", "2"):
        raise ValueError(f"movimento inválido: {move!r}")
    return face, {"": 1, "2": 2, "'": 3}[suffix]


def inverse_move(move):
    face, q = parse_move(move)
    return face + {1: "'", 2: "2", 3: ""}[q]


def to_letters(moves):
    """Lista de movimentos em notação -> string do alfabeto do robô."""
    return "".join(MOVE_TABLE[m] for m in moves)


def from_letters(letters):
    """String do alfabeto do robô -> lista de movimentos em notação."""
    return [LETTER_TO_MOVE[ch] for ch in letters.upper()]


def random_scramble(length=20, rng=random):
    """Embaralhamento aleatório sem repetir a face do movimento anterior."""
    moves, last = [], None
    while len(moves) < length:
        face = rng.choice(FACES)
        if face == last:
            continue
        moves.append(face + rng.choice(("", "'", "2")))
        last = face
    return moves


class Cubie:
    __slots__ = ("pos", "stickers")

    def __init__(self, pos, stickers):
        self.pos = pos                  # (x, y, z) inteiros
        self.stickers = stickers        # {normal: cor}


class CubeModel:
    """Estado do cubo por peças. Começa resolvido."""

    def __init__(self):
        self.reset()

    def reset(self):
        cubies = {}
        for x in (-1, 0, 1):
            for y in (-1, 0, 1):
                for z in (-1, 0, 1):
                    if (x, y, z) != (0, 0, 0):
                        cubies[(x, y, z)] = Cubie((x, y, z), {})
        for face in FACES:
            for r in range(3):
                for c in range(3):
                    pos, n = facelet_coord(face, r, c)
                    cubies[pos].stickers[n] = FACE_COLOR[face]
        self.cubies = list(cubies.values())

    # ------------------------------------------------------------------
    def layer(self, face):
        axis, value, _ = FACE_AXIS[face]
        return [cb for cb in self.cubies if cb.pos[axis] == value]

    def apply(self, move):
        face, quarters = parse_move(move)
        m = quarter_matrix(FACE_AXIS[face][2], quarters)
        for cb in self.layer(face):
            cb.pos = mat_vec(m, cb.pos)
            cb.stickers = {mat_vec(m, n): col for n, col in cb.stickers.items()}

    def apply_all(self, moves):
        for mv in moves:
            self.apply(mv)

    # ------------------------------------------------------------------
    def _sticker(self, pos, normal):
        for cb in self.cubies:
            if cb.pos == pos:
                return cb.stickers.get(normal)
        return None

    def to_state(self):
        """Estado no formato do contrato: 6 listas de 8 cores, ordem URFDLB."""
        state = []
        for face in FACES:
            row = [None] * 8
            for pos in range(8):
                g = CW_TO_GRID[pos]
                row[pos] = self._sticker(*facelet_coord(face, g // 3, g % 3))
            state.append(row)
        return state

    def set_state(self, state):
        """Carrega um estado do contrato (ex.: a leitura do robô)."""
        self.reset()
        index = {cb.pos: cb for cb in self.cubies}
        for f, face in enumerate(FACES):
            for pos in range(8):
                g = CW_TO_GRID[pos]
                p, n = facelet_coord(face, g // 3, g % 3)
                index[p].stickers[n] = state[f][pos]

    def is_solved(self):
        return all(all(c == FACE_COLOR[f] for c in row)
                   for f, row in zip(FACES, self.to_state()))
