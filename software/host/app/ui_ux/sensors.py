"""Mapa dos sensores sobre o cubo planificado.

Mostra os 12 sensores na casa que cada um lê com o cubo no HOME:
  - borda: resultado do último scan (verde responde, vermelha muda, cinza
    ainda não verificado);
  - preenchimento: última cor lida pelo sensor (k_<ns>*);
  - texto: a tag do sensor (Uq, Uc, ...).
Clicar num sensor pede a leitura só dele. O painel não fala com o robô: os
cliques e botões chamam callbacks recebidos de fora (main_ui).
"""

import tkinter as tk

import customtkinter as ctk

from app.ui_ux import settings as S
from app.ui_ux.hud import net_size, resolve_bg, sticker_xy

IDLE_FILL = "#262626"           # casas que nenhum sensor lê
STATUS_COLOR = {True: S.OK_COLOR, False: S.ERR_COLOR, None: "#8A8A8A"}
DARK_TEXT = {"W", "Y", "O", None}   # cores claras -> texto escuro
HINT = "Clique num sensor para lê-lo (k_). O R/O aqui é por adesivo, sem a resolução por peça."


class SensorMap(ctk.CTkFrame):

    def __init__(self, master, on_read, on_scan, on_read_all, **kw):
        super().__init__(master, **kw)
        self._on_read = on_read
        self._enabled = False
        self._status = [None] * len(S.SENSORS)     # por NS: True / False / None
        self._reads = [None] * len(S.SENSORS)      # por NS: 'W'..'B' / 'X' / None
        self._home = {}                            # (face, grid_i) -> ns
        for ns, (_, face, pos) in enumerate(S.SENSORS):
            self._home[(face, S.CW_TO_GRID[pos])] = ns

        width, _ = net_size()
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=12)
        self._scan_btn = ctk.CTkButton(bar, text="Scan", width=70, height=28, command=on_scan)
        self._scan_btn.pack(side="left")
        self._all_btn = ctk.CTkButton(bar, text="Ler todos", width=84, height=28,
                                      command=on_read_all)
        self._all_btn.pack(side="left", padx=6)
        self._summary = ctk.CTkLabel(bar, text="", anchor="e", text_color=S.INFO_COLOR)
        self._summary.pack(side="right")

        self._caption = ctk.CTkLabel(self, anchor="w", text_color=S.INFO_COLOR,
                                     wraplength=width, text=HINT)
        self._caption.pack(fill="x", padx=12, pady=(4, 0))
        self._canvas = tk.Canvas(self, width=width, height=net_size()[1],
                                 highlightthickness=0, bg=resolve_bg(self))
        self._canvas.pack(padx=12, pady=(4, 2))
        ctk.CTkLabel(self, anchor="w", text_color=S.INFO_COLOR, font=ctk.CTkFont(size=11),
                     wraplength=width,
                     text="Borda: verde responde · vermelha muda · cinza não verificado"
                     ).pack(fill="x", padx=12, pady=(0, 4))
        self.redraw()
        self.set_state(False)

    # ------------------------------------------------------------------
    def set_state(self, enabled):
        """Habilita leituras (conectado e sem operação em curso)."""
        self._enabled = enabled
        state = "normal" if enabled else "disabled"
        self._scan_btn.configure(state=state)
        self._all_btn.configure(state=state)

    def set_scan(self, bools_by_channel):
        """Resultado do s0* (12 bools na ordem de canal físico)."""
        for ns in range(len(S.SENSORS)):
            self._status[ns] = bool(bools_by_channel[S.MUX_CHANNEL[ns]])
        self.redraw()

    def set_read(self, ns, color):
        self._reads[ns] = color
        if color is not None:
            self._status[ns] = True            # respondeu ao k_
        self.redraw()

    def clear_reads(self):
        self._reads = [None] * len(S.SENSORS)
        self.redraw()

    # ------------------------------------------------------------------
    def describe(self, ns):
        tag, face, pos = S.SENSORS[ns]
        papel = "quina" if ns % 2 == 0 else "aresta"
        status = {True: "responde", False: "MUDO", None: "não verificado"}[self._status[ns]]
        read = self._reads[ns]
        cor = f"leu {read}" if read else "sem leitura"
        return (f"{tag} · NS {ns} · canal {S.MUX_CHANNEL[ns]} · {S.FACE_NAMES[face]}, "
                f"{papel} · {status} · {cor}")

    def redraw(self):
        c = self._canvas
        c.delete("all")
        for face in S.FACES:
            for i in range(9):
                x, y = sticker_xy(face, i)
                ns = self._home.get((face, i))
                if i == 4:                                     # centro fixo
                    c.create_rectangle(x, y, x + S.STICKER_PX, y + S.STICKER_PX,
                                       fill=S.STICKER_COLORS[S.FACE_CENTER[face]],
                                       outline="#111111")
                    c.create_text(x + S.STICKER_PX / 2, y + S.STICKER_PX / 2, text=face,
                                  fill="#111111", font=("Segoe UI", 11, "bold"))
                elif ns is None:
                    c.create_rectangle(x, y, x + S.STICKER_PX, y + S.STICKER_PX,
                                       fill=IDLE_FILL, outline="#111111")
                else:
                    self._draw_sensor(ns, x, y)
        self._update_summary()

    def _draw_sensor(self, ns, x, y):
        c = self._canvas
        read = self._reads[ns]
        fill = S.STICKER_COLORS.get(read, S.STICKER_COLORS[None]) if read != "X" else "#5A2A2A"
        tags = ("sensor", f"ns{ns}")
        c.create_rectangle(x + 1, y + 1, x + S.STICKER_PX - 1, y + S.STICKER_PX - 1,
                           fill=fill, outline=STATUS_COLOR[self._status[ns]], width=3, tags=tags)
        text_color = "#111111" if read in DARK_TEXT and read is not None else "#F2F2F2"
        c.create_text(x + S.STICKER_PX / 2, y + S.STICKER_PX / 2, text=S.SENSORS[ns][0],
                      fill=text_color, font=("Segoe UI", 9, "bold"), tags=tags)
        c.tag_bind(f"ns{ns}", "<Button-1>", lambda e, n=ns: self._click(n))
        c.tag_bind(f"ns{ns}", "<Enter>", lambda e, n=ns: self._hover(n))
        c.tag_bind(f"ns{ns}", "<Leave>", lambda e: self._hover(None))

    def _hover(self, ns):
        if ns is None:
            self._canvas.configure(cursor="")
            self._caption.configure(text=HINT)
        else:
            self._canvas.configure(cursor="hand2" if self._enabled else "")
            self._caption.configure(text=self.describe(ns))

    def _click(self, ns):
        self._on_read(ns)

    def _update_summary(self):
        parts = []
        checked = [s for s in self._status if s is not None]
        if checked:
            parts.append(f"respondem {sum(checked)}/{len(S.SENSORS)}")
        reads = [(ns, r) for ns, r in enumerate(self._reads) if r is not None]
        if reads:
            own = sum(1 for ns, r in reads if r == S.FACE_CENTER[S.SENSORS[ns][1]])
            parts.append(f"cor da face {own}/{len(reads)}")
        self._summary.configure(text=" · ".join(parts))
