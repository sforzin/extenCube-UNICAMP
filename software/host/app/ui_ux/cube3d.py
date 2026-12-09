"""Cubo 3D interativo: visualização, teclado e espelhamento no robô.

Desenhado à mão num tk.Canvas (sem bibliotecas 3D): 26 peças, faces com
remoção das que estão de costas, ordem de pintura por profundidade e luz
simples. O estado vem de cube_model.CubeModel, o mesmo modelo validado contra
os embaralhamentos lidos pelo robô.

Controles:
  - arrastar com o mouse gira a vista;
  - U R F D L B: giro horário da face; Shift + tecla: 180°;
    ' (aspas simples) antes da tecla, ou Ctrl + tecla: anti-horário;
  - Backspace ou Ctrl+Z: desfazer; Esc: cancela o ' pendente.
"""

import math
import time
import tkinter as tk

import customtkinter as ctk

from app.ui_ux import settings as S
from app.ui_ux.hud import resolve_bg
from cube_model import (FACE_AXIS, CubeModel, inverse_move, parse_move,
                        random_scramble, to_letters)

DEFAULT_YAW, DEFAULT_PITCH = -35.0, 25.0
HALF = 0.47                       # meia aresta de cada peça (folga entre peças)
STICKER = 0.38                    # meia aresta do adesivo
CAMERA = 9.0                      # distância da câmera (perspectiva leve)
LIGHT = (0.35, 0.6, 0.72)         # direção da luz no espaço da vista
BODY = (24, 24, 24)
QUARTER_MS, MIN_MS = 220, 60      # duração de um quarto de volta (acelera com fila)

FACE_KEYS = {"u": "U", "r": "R", "f": "F", "d": "D", "l": "L", "b": "B"}
QUOTE_KEYS = {"apostrophe", "quoteright", "quotedbl", "dead_acute", "acute",
              "dead_apostrophe", "grave", "quoteleft"}
SHIFT, CTRL = 0x0001, 0x0004


# ----------------------------------------------------------------------
# Álgebra mínima
# ----------------------------------------------------------------------
def _rot_xy(yaw, pitch):
    cy, sy = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    cp, sp = math.cos(math.radians(pitch)), math.sin(math.radians(pitch))
    ry = [[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]]
    rx = [[1, 0, 0], [0, cp, -sp], [0, sp, cp]]
    return [[sum(rx[i][k] * ry[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def _axis_angle(n, deg):
    """Matriz de rotação de ``deg`` graus em torno do eixo unitário n."""
    a = math.radians(deg)
    c, s, t = math.cos(a), math.sin(a), 1 - math.cos(a)
    x, y, z = n
    return [[t * x * x + c, t * x * y - s * z, t * x * z + s * y],
            [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
            [t * x * z - s * y, t * y * z + s * x, t * z * z + c]]


def _mv(m, v):
    return (m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
            m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
            m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2])


def _shade(hex_or_rgb, k):
    if isinstance(hex_or_rgb, str):
        h = hex_or_rgb.lstrip("#")
        rgb = tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    else:
        rgb = hex_or_rgb
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(c * k))) for c in rgb)


_DIRS = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]


def _tangents(n):
    if n[0]:
        return (0, 1, 0), (0, 0, 1)
    if n[1]:
        return (1, 0, 0), (0, 0, 1)
    return (1, 0, 0), (0, 1, 0)


# ----------------------------------------------------------------------
# Vista 3D
# ----------------------------------------------------------------------
class Cube3DView(tk.Canvas):
    """Canvas que desenha um CubeModel e anima os giros de camada."""

    def __init__(self, master, model, on_key_move, on_undo, **kw):
        super().__init__(master, highlightthickness=2, **kw)
        self.model = model
        self._on_key_move = on_key_move
        self._on_undo = on_undo
        self.yaw, self.pitch = DEFAULT_YAW, DEFAULT_PITCH
        self._drag = None
        self._queue = []                 # movimentos aguardando animação
        self._anim = None                # dict do giro em curso
        self._after_id = None
        self.on_applied = None           # callback(move) ao concluir cada giro
        self.inverse_armed = False
        self._focused = False

        bg = self.cget("bg")
        self.configure(highlightbackground=bg, highlightcolor="#42A5F5")
        self.bind("<Configure>", lambda e: self.render())
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._motion)
        self.bind("<Double-Button-1>", lambda e: self.reset_view())
        self.bind("<KeyPress>", self._key)
        self.bind("<FocusIn>", lambda e: self._set_focus(True))
        self.bind("<FocusOut>", lambda e: self._set_focus(False))

    # --- vista ---------------------------------------------------------
    def reset_view(self):
        self.yaw, self.pitch = DEFAULT_YAW, DEFAULT_PITCH
        self.render()

    def _press(self, e):
        self.focus_set()
        self._drag = (e.x, e.y, self.yaw, self.pitch)

    def _motion(self, e):
        if not self._drag:
            return
        x0, y0, yaw0, pitch0 = self._drag
        self.yaw = yaw0 + (e.x - x0) * 0.6
        self.pitch = max(-89.0, min(89.0, pitch0 + (e.y - y0) * 0.6))
        self.render()

    def _set_focus(self, on):
        self._focused = on
        if not on:
            self.inverse_armed = False
        self.render()

    # --- teclado -------------------------------------------------------
    def _key(self, e):
        ks = e.keysym
        if ks in QUOTE_KEYS:
            self.inverse_armed = not self.inverse_armed
            self.render()
            return "break"
        if ks == "Escape":
            self.inverse_armed = False
            self.render()
            return "break"
        if ks == "BackSpace" or (ks.lower() == "z" and e.state & CTRL):
            self._on_undo()
            return "break"
        inverse = False
        if ks.lower() == "uacute":            # ' + u em teclado com acento morto
            ks, inverse = "u", True
        face = FACE_KEYS.get(ks.lower())
        if not face:
            return None
        if e.state & SHIFT:
            move = face + "2"
        elif inverse or self.inverse_armed or e.state & CTRL:
            move = face + "'"
        else:
            move = face
        self.inverse_armed = False
        self._on_key_move(move)
        return "break"

    # --- animação ------------------------------------------------------
    def enqueue(self, moves):
        self._queue.extend(moves)
        if not self._anim:
            self._next()

    def clear_queue(self):
        self._queue.clear()

    @property
    def animating(self):
        return self._anim is not None or bool(self._queue)

    def finish_now(self):
        """Aplica sem animação tudo o que está pendente (ex.: antes de recarregar)."""
        if self._after_id:
            self.after_cancel(self._after_id)
            self._after_id = None
        pending = ([self._anim["move"]] if self._anim else []) + self._queue
        self._anim, self._queue = None, []
        for mv in pending:
            self.model.apply(mv)
        self.render()

    def _next(self):
        if not self._queue:
            self._anim = None
            self.render()
            return
        move = self._queue.pop(0)
        face, quarters = parse_move(move)
        turns = 2 if quarters == 2 else 1
        per = max(MIN_MS, QUARTER_MS / (1 + len(self._queue) / 4))
        self._anim = {
            "move": move,
            "axis": FACE_AXIS[face][2],
            "angle": {1: -90.0, 2: -180.0, 3: 90.0}[quarters],
            "layer": set(id(cb) for cb in self.model.layer(face)),
            "t0": time.monotonic(),
            "dur": per * turns / 1000.0,
        }
        self._tick()

    def _tick(self):
        a = self._anim
        if a is None:
            return
        frac = (time.monotonic() - a["t0"]) / a["dur"]
        if frac >= 1.0:
            self.model.apply(a["move"])
            self._anim = None
            if self.on_applied:
                self.on_applied(a["move"])
            self._next()
            return
        self.render(frac=frac * frac * (3 - 2 * frac))      # suavização
        self._after_id = self.after(16, self._tick)

    # --- desenho -------------------------------------------------------
    def render(self, frac=None):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 20 or h < 20:
            return
        self.delete("all")
        view = _rot_xy(self.yaw, self.pitch)
        scale = min(w, h) / 5.6
        cx, cy = w / 2, h / 2
        anim = self._anim
        rot = None
        if anim is not None:
            f = 0.0 if frac is None else frac
            rot = _axis_angle(anim["axis"], anim["angle"] * f)

        def project(p):
            k = CAMERA / (CAMERA - p[2])
            return cx + scale * p[0] * k, cy - scale * p[1] * k

        items = []
        for cb in self.model.cubies:
            moving = rot is not None and id(cb) in anim["layer"]

            def world(v, moving=moving):
                return _mv(rot, v) if moving else v

            center = _mv(view, world(cb.pos))
            items.append((center[2], cb, world, center))
        items.sort(key=lambda t: t[0])

        for _, cb, world, _ in items:
            for n in _DIRS:
                nv = _mv(view, world(n))
                fc_model = tuple(cb.pos[i] + n[i] * HALF for i in range(3))
                fc = _mv(view, world(fc_model))
                # visível se a normal aponta para a câmera (com perspectiva)
                to_cam = (-fc[0], -fc[1], CAMERA - fc[2])
                if nv[0] * to_cam[0] + nv[1] * to_cam[1] + nv[2] * to_cam[2] <= 0:
                    continue
                light = max(0.0, nv[0] * LIGHT[0] + nv[1] * LIGHT[1] + nv[2] * LIGHT[2])
                k = 0.55 + 0.5 * light
                u, v = _tangents(n)
                self._quad(cb, world, view, project, n, u, v, HALF, _shade(BODY, 0.7 + 0.6 * light))
                color = cb.stickers.get(n)
                if color:
                    self._quad(cb, world, view, project, n, u, v, STICKER,
                               _shade(S.STICKER_COLORS[color], k), lift=0.002)

        if self.inverse_armed:
            self.create_text(10, 10, anchor="nw", fill="#FB8C00",
                             font=("Segoe UI", 11, "bold"),
                             text="'  anti-horário: escolha a face")
        if not self._focused:
            self.create_text(w / 2, h - 6, anchor="s", fill="#8A8A8A",
                             font=("Segoe UI", 9), text="Clique no cubo para usar o teclado")

    def _quad(self, cb, world, view, project, n, u, v, half, fill, lift=0.0):
        pts = []
        for su, sv in ((1, 1), (1, -1), (-1, -1), (-1, 1)):
            p = tuple(cb.pos[i] + n[i] * (HALF + lift) + (u[i] * su + v[i] * sv) * half
                      for i in range(3))
            pts.extend(project(_mv(view, world(p))))
        self.create_polygon(pts, fill=fill, outline="#0a0a0a")


# ----------------------------------------------------------------------
# Painel (vista + botões + histórico + espelhamento)
# ----------------------------------------------------------------------
class Cube3DPanel(ctk.CTkFrame):
    """Cubo 3D com controles. ``on_robot_moves(moves)`` envia ao robô."""

    def __init__(self, master, on_robot_moves, **kw):
        super().__init__(master, **kw)
        self._on_robot_moves = on_robot_moves
        self._connected = False
        self.model = CubeModel()
        self._history = []               # [(movimento, enviado_ao_robô)]
        self._origin = "resolvido"

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=10)
        self.mirror = ctk.CTkSwitch(top, text="Espelhar no robô", command=self._refresh)
        self.mirror.pack(side="left")
        ctk.CTkButton(top, text="Zerar", width=58, height=26, fg_color="transparent",
                      border_width=1, command=self.reset).pack(side="right")
        ctk.CTkButton(top, text="Embaralhar", width=90, height=26,
                      command=self.scramble).pack(side="right", padx=6)
        self._origin_lbl = ctk.CTkLabel(self, text="", anchor="w", text_color=S.INFO_COLOR,
                                        font=ctk.CTkFont(size=11))
        self._origin_lbl.pack(fill="x", padx=12)

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=10)
        self.view = Cube3DView(body, self.model, on_key_move=self.user_move,
                               on_undo=self.undo, width=300, height=250,
                               bg=resolve_bg(self))
        self.view.pack(side="left", fill="both", expand=True)
        self.view.on_applied = lambda mv: None

        pad = ctk.CTkFrame(body, fg_color="transparent")
        pad.pack(side="left", padx=(6, 0))
        for r, face in enumerate("URFDLB"):
            for c, suffix in enumerate(("", "'", "2")):
                mv = face + suffix
                ctk.CTkButton(pad, text=mv, width=38, height=26,
                              fg_color=S.STICKER_COLORS[S.FACE_CENTER[face]] if c == 0 else None,
                              text_color="#111111" if c == 0 and face in "UDL" else None,
                              command=lambda m=mv: self.user_move(m)
                              ).grid(row=r, column=c, padx=1, pady=1)
        ctk.CTkButton(pad, text="Desfazer", height=26, width=118, command=self.undo
                      ).grid(row=6, column=0, columnspan=3, pady=(6, 1))
        ctk.CTkButton(pad, text="Vista inicial", height=26, width=118, fg_color="transparent",
                      border_width=1, command=self.view.reset_view
                      ).grid(row=7, column=0, columnspan=3, pady=1)

        ctk.CTkLabel(self, anchor="w", justify="left", wraplength=430, text_color=S.INFO_COLOR,
                     font=ctk.CTkFont(size=11),
                     text="Teclas U R F D L B · Shift = 180° · ' antes da tecla (ou Ctrl) = "
                          "anti-horário · Backspace desfaz · arraste para girar, "
                          "duplo clique volta à vista inicial"
                     ).pack(fill="x", padx=12, pady=(2, 0))
        bottom = ctk.CTkFrame(self, fg_color="transparent")
        bottom.pack(fill="x", padx=10, pady=(2, 6))
        self._hist_lbl = ctk.CTkLabel(bottom, text="", anchor="w", justify="left",
                                      wraplength=300, font=ctk.CTkFont(family="Consolas", size=11))
        self._hist_lbl.pack(side="left", fill="x", expand=True)
        ctk.CTkButton(bottom, text="Limpar", width=58, height=26, fg_color="transparent",
                      border_width=1, command=self.clear_history).pack(side="right")
        self._send_btn = ctk.CTkButton(bottom, text="Enviar", width=82, height=26,
                                       command=self.send_pending)
        self._send_btn.pack(side="right", padx=6)
        self._refresh()

    # ------------------------------------------------------------------
    # Entradas do usuário
    # ------------------------------------------------------------------
    def user_move(self, move):
        mirror = self._mirroring()
        self._history.append((move, mirror))
        self.view.enqueue([move])
        if mirror:
            self._on_robot_moves([move])
        self._refresh()

    def undo(self):
        if not self._history:
            return
        move, sent = self._history[-1]
        if not sent:                       # ainda não foi ao robô: só cancela
            self._history.pop()
            self.view.enqueue([inverse_move(move)])
            self._refresh()
        else:
            self.user_move(inverse_move(move))

    def scramble(self, length=20):
        for mv in random_scramble(length):
            self.user_move(mv)

    def send_pending(self):
        pending = [m for m, sent in self._history if not sent]
        if not pending or not self._connected:
            return
        self._history = [(m, True) for m, _ in self._history]
        self._on_robot_moves(pending)
        self._refresh()

    def clear_history(self):
        self._history = []
        self._refresh()

    def reset(self):
        """Declara o cubo resolvido (não move o robô)."""
        self.view.finish_now()
        self.model.reset()
        self._history = []
        self._origin = "resolvido"
        self.view.render()
        self._refresh()

    # ------------------------------------------------------------------
    # Entradas do sistema
    # ------------------------------------------------------------------
    def load_state(self, state, origin):
        """Adota um estado lido do robô (6x8, contrato)."""
        self.view.finish_now()
        self.model.set_state(state)
        self._history = []
        self._origin = origin
        self.view.render()
        self._refresh()

    def play(self, moves, origin=None):
        """Anima movimentos que o robô está executando (não reenviados)."""
        self.view.enqueue(list(moves))
        if origin:
            self._origin = origin
        self._refresh()

    def set_state(self, connected):
        self._connected = connected
        self.mirror.configure(state="normal" if connected else "disabled")
        if not connected and self.mirror.get():
            self.mirror.deselect()
        self._refresh()

    # ------------------------------------------------------------------
    def _mirroring(self):
        return self._connected and bool(self.mirror.get())

    def _refresh(self):
        pending = sum(1 for _, sent in self._history if not sent)
        moves = [m for m, _ in self._history]
        shown = " ".join(moves[-24:])
        if len(moves) > 24:
            shown = "… " + shown
        self._hist_lbl.configure(
            text=f"Histórico ({len(moves)}): {shown}" if moves else "Histórico vazio.")
        can_send = self._connected and pending > 0
        self._send_btn.configure(text=f"Enviar {pending}" if pending else "Enviar",
                                 state="normal" if can_send else "disabled")
        mode = ("espelhando: cada movimento vai ao robô" if self._mirroring()
                else "simulação: os movimentos não vão ao robô" if self._connected
                else "simulação (desconectado)")
        self._origin_lbl.configure(text=f"Origem: {self._origin} · {mode}")

    @staticmethod
    def letters(moves):
        return to_letters(moves)
