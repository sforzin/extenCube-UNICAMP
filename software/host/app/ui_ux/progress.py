"""Painel de andamento: cronômetro da operação e evolução das etapas.

O firmware não manda notícias no meio de um comando (só responde no fim),
então o andamento é medido na interface: cada etapa tem seu cronômetro, e a
duração de execuções anteriores serve de estimativa para as próximas.

As durações ficam em ~/.raiden/tempos.json, separadas por modo de operação
(um sensoriamento no modo Demo leva milissegundos; no Real, dezenas de
segundos). Se o arquivo não puder ser lido ou gravado, o painel funciona igual,
só sem estimativas.
"""

import json
import statistics
import time
from pathlib import Path

import customtkinter as ctk

from app.ui_ux import settings as S

TICK_MS = 100                 # atualização do cronômetro
HISTORY = 5                   # durações guardadas por etapa (estimativa = mediana)
RUN_COLOR = "#42A5F5"


def fmt_clock(secs):
    """Cronômetro principal: MM:SS.d"""
    m, s = divmod(max(secs, 0.0), 60)
    return f"{int(m):02d}:{s:04.1f}"


def fmt_dur(secs):
    """Duração curta: '0.4 s', '12 s', '1m 05s'."""
    if secs < 10:
        return f"{secs:.1f} s"
    if secs < 60:
        return f"{secs:.0f} s"
    m, s = divmod(int(round(secs)), 60)
    return f"{m}m {s:02d}s"


class StageTimes:
    """Histórico de durações por etapa, persistido em JSON."""

    def __init__(self, path=None):
        self._path = Path(path) if path else Path.home() / ".raiden" / "tempos.json"
        try:
            self._data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._data = {}

    def estimate(self, key):
        values = self._data.get(key) if key else None
        return statistics.median(values) if values else None

    def record(self, key, secs):
        if not key:
            return
        values = (self._data.get(key) or [])[-(HISTORY - 1):] + [round(secs, 2)]
        self._data[key] = values
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps(self._data, indent=1), encoding="utf-8")
        except OSError:
            pass


class _StageRow:
    """Uma linha do painel: ícone, nome da etapa e tempo."""

    def __init__(self, master, label, estimate):
        self.label = label
        self.estimate = estimate
        self.state = "pending"          # pending | running | ok | err
        self.started = None
        self.duration = None
        row = ctk.CTkFrame(master, fg_color="transparent")
        row.pack(fill="x", pady=1)
        self._icon = ctk.CTkLabel(row, text="○", width=22, text_color=S.INFO_COLOR,
                                  font=ctk.CTkFont(size=14))
        self._icon.pack(side="left")
        self._name = ctk.CTkLabel(row, text=label, anchor="w", text_color=S.INFO_COLOR)
        self._name.pack(side="left", fill="x", expand=True)
        self._time = ctk.CTkLabel(row, text="", text_color=S.INFO_COLOR,
                                  font=ctk.CTkFont(family="Consolas", size=12))
        self._time.pack(side="right")
        self.render()

    def render(self, now=None):
        if self.state == "pending":
            self._icon.configure(text="○", text_color=S.INFO_COLOR)
            self._name.configure(text_color=S.INFO_COLOR)
            self._time.configure(text=f"~{fmt_dur(self.estimate)}" if self.estimate else "",
                                 text_color=S.INFO_COLOR)
        elif self.state == "running":
            elapsed = (now or time.monotonic()) - self.started
            extra = f" / ~{fmt_dur(self.estimate)}" if self.estimate else ""
            self._icon.configure(text="●", text_color=RUN_COLOR)
            self._name.configure(text_color=("gray10", "gray95"))
            self._time.configure(text=fmt_dur(elapsed) + extra, text_color=RUN_COLOR)
        else:
            ok = self.state == "ok"
            color = S.OK_COLOR if ok else S.ERR_COLOR
            self._icon.configure(text="✓" if ok else "✗", text_color=color)
            self._name.configure(text_color=("gray10", "gray95"))
            self._time.configure(text=fmt_dur(self.duration or 0.0), text_color=color)


class ProgressPanel(ctk.CTkFrame):
    """Cronômetro + lista de etapas da operação em curso (ou da última)."""

    def __init__(self, master, times=None):
        super().__init__(master)
        self.times = times or StageTimes()
        self._rows = []
        self._keys = []
        self._t0 = None
        self._active = False
        self._ticking = False

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=12, pady=(10, 0))
        ctk.CTkLabel(head, text="Andamento",
                     font=ctk.CTkFont(size=15, weight="bold")).pack(side="left")

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=12, pady=(4, 0))
        self._title = ctk.CTkLabel(top, text="Nenhuma operação ainda.", anchor="w",
                                   text_color=S.INFO_COLOR, font=ctk.CTkFont(size=13))
        self._title.pack(side="left", fill="x", expand=True)
        self._clock = ctk.CTkLabel(top, text=fmt_clock(0), text_color=S.INFO_COLOR,
                                   font=ctk.CTkFont(family="Consolas", size=26, weight="bold"))
        self._clock.pack(side="right")

        self._bar = ctk.CTkProgressBar(self, height=8)
        self._bar.pack(fill="x", padx=12, pady=(6, 4))
        self._bar.set(0)

        self._list = ctk.CTkFrame(self, fg_color="transparent")
        self._list.pack(fill="x", padx=12)
        self._footer = ctk.CTkLabel(self, text="", anchor="w", text_color=S.INFO_COLOR,
                                    font=ctk.CTkFont(size=12))
        self._footer.pack(fill="x", padx=12, pady=(2, 10))

    @property
    def active(self):
        return self._active

    # ------------------------------------------------------------------
    def start(self, title, labels, keys):
        """Nova operação. keys[i] = chave de estimativa da etapa i (ou None)."""
        for child in self._list.winfo_children():
            child.destroy()
        self._keys = list(keys)
        self._rows = [_StageRow(self._list, lab, self.times.estimate(k))
                      for lab, k in zip(labels, keys)]
        self._t0 = time.monotonic()
        self._active = True
        self._title.configure(text=title, text_color=("gray10", "gray95"))
        self._clock.configure(text_color=RUN_COLOR)
        self._bar.configure(progress_color=RUN_COLOR)

        estimates = [r.estimate for r in self._rows]
        self._total_est = (max(sum(estimates), 0.1)
                           if all(e is not None for e in estimates) else None)
        if self._total_est:
            self._bar.configure(mode="determinate")
            self._bar.set(0)
            self._footer.configure(text=f"Estimativa total ~{fmt_dur(self._total_est)}",
                                   text_color=S.INFO_COLOR)
        else:
            self._bar.configure(mode="indeterminate")
            self._bar.start()
            self._footer.configure(text="Sem estimativa completa (etapa sem histórico).",
                                   text_color=S.INFO_COLOR)
        if not self._ticking:
            self._ticking = True
            self.after(TICK_MS, self._tick)

    def stage_started(self, i):
        row = self._rows[i]
        row.state = "running"
        row.started = time.monotonic()
        row.render()

    def stage_finished(self, i, ok):
        row = self._rows[i]
        row.duration = time.monotonic() - (row.started or self._t0)
        row.state = "ok" if ok else "err"
        row.render()
        if ok:
            self.times.record(self._keys[i], row.duration)

    def finish(self, ok, message=None):
        """Encerra a operação. Uma etapa ainda 'rodando' vira falha (exceção)."""
        if not self._active:
            return
        total = time.monotonic() - self._t0
        for row in self._rows:
            if row.state == "running":
                row.duration = time.monotonic() - row.started
                row.state = "err"
                row.render()
                ok = False
        self._active = False
        color = S.OK_COLOR if ok else S.ERR_COLOR
        self._clock.configure(text=fmt_clock(total), text_color=color)
        self._bar.stop()
        self._bar.configure(mode="determinate", progress_color=color)
        self._bar.set(1)
        if message is None:
            failed = next((r.label for r in self._rows if r.state == "err"), None)
            message = (f"Concluído em {fmt_dur(total)}." if ok
                       else f"Falhou em “{failed}” após {fmt_dur(total)}.")
        self._footer.configure(text=message, text_color=color)

    # ------------------------------------------------------------------
    def _tick(self):
        if not self._active:
            self._ticking = False
            return
        now = time.monotonic()
        elapsed = now - self._t0
        self._clock.configure(text=fmt_clock(elapsed))
        for row in self._rows:
            if row.state == "running":
                row.render(now)
        if self._total_est:
            # Progresso pelas etapas concluídas + parte estimada da etapa atual,
            # limitado a 97% para não "chegar ao fim" antes da resposta do robô.
            done = sum(r.estimate for r in self._rows if r.state in ("ok", "err"))
            cur = next((r for r in self._rows if r.state == "running"), None)
            if cur:
                done += min(now - cur.started, cur.estimate)
            self._bar.set(min(done / self._total_est, 0.97) if self._total_est else 0)
            remaining = self._total_est - done
            self._footer.configure(text=f"Restante estimado ~{fmt_dur(max(remaining, 0))}"
                                   if remaining > 0.5 else "Quase lá…")
        self.after(TICK_MS, self._tick)
