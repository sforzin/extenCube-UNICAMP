"""Orquestra a GUI: monta a janela e liga os controles ao sistema.

A GUI é só uma cliente da classe Raiden (app/main_raiden.py), sem alterá-la:
as mesmas etapas que o menu do terminal usa, agora disparadas por botões.
Toda operação roda fora da thread da janela (TaskRunner, em outer.py), e os
fluxos são executados etapa a etapa para mostrar o andamento de cada uma.
"""

import time
from tkinter import messagebox

import customtkinter as ctk

from common import StepResult
from app.communication import SerialConnectionError
from app.communication.embedded import ProtocolError
from app.communication.outer import TaskRunner
from app.main_raiden import Raiden, Mode
from app.ui_ux import settings as S
from app.ui_ux.controls import ControlPanel
from app.ui_ux.hud import CubeNet, LogPanel, SolutionPanel, StatusBar
from app.ui_ux.progress import ProgressPanel
from app.ui_ux.sensors import SensorMap
from app.ui_ux.cube3d import Cube3DPanel
from cube_model import from_letters, to_letters


class RaidenApp(ctk.CTk):

    def __init__(self):
        super().__init__()
        self.title(S.APP_TITLE)
        self.geometry(S.WINDOW_SIZE)
        self.minsize(*S.MIN_SIZE)

        self.rd = None                 # instância de Raiden quando conectado
        self._mode_label = ""
        self._state = None             # último estado lido (6x8)
        self._solution = None          # última solução (dict do solver)
        self.runner = TaskRunner(self.after)
        self._robot_queue = []         # movimentos do cubo 3D aguardando o robô

        self.grid_columnconfigure(1, weight=0)
        self.grid_rowconfigure(0, weight=1)

        self.controls = ControlPanel(self, {
            "connect": self.on_connect,
            "prepare": self.on_prepare,
            "solve_and_execute": self.on_solve_and_execute,
            "scan": self.on_scan,
            "calibrate": lambda: self._single("Calibração (c0)", lambda: self.rd.calibrate(),
                                              key="c0"),
            "calibrate_ro": lambda: self._single("Calibração R/O (c1)",
                                                 lambda: self.rd.calibrate_ro(), key="c1"),
            "sense": self.on_sense,
            "solve": self.on_solve,
            "execute": self.on_execute,
            "send_sequence": self.on_send_sequence,
            "method": self.on_method,
            "speed_gap": self.on_speed_gap,
        })
        self.controls.grid(row=0, column=0, sticky="nsw", padx=(10, 5), pady=10)

        # Centro: cubo + solução.  Direita: andamento + registro.
        center = ctk.CTkFrame(self, fg_color="transparent")
        center.grid(row=0, column=1, sticky="nsew", padx=5, pady=10)
        center.grid_columnconfigure(0, weight=1)
        self.tabs = ctk.CTkTabview(center, height=440, command=self._on_tab)
        self.tabs.grid(row=0, column=0, sticky="ew")
        self.tabs.add("Estado do cubo")
        self.tabs.add("Cubo 3D")
        self.tabs.add("Sensores")
        self.cube3d = Cube3DPanel(self.tabs.tab("Cubo 3D"), on_robot_moves=self.queue_robot_moves,
                                  fg_color="transparent")
        self.cube3d.pack(fill="both", expand=True)
        self.cube = CubeNet(self.tabs.tab("Estado do cubo"), title=False, fg_color="transparent")
        self.cube.pack(fill="both", expand=True)
        self.sensor_map = SensorMap(self.tabs.tab("Sensores"), on_read=self.on_read_sensor,
                                    on_scan=self.on_scan, on_read_all=self.on_read_all,
                                    fg_color="transparent")
        self.sensor_map.pack(fill="both", expand=True)
        self.solution = SolutionPanel(center)
        self.solution.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        right = ctk.CTkFrame(self, fg_color="transparent")
        right.grid(row=0, column=2, sticky="nsew", padx=(5, 10), pady=10)
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(1, weight=1)
        self.progress = ProgressPanel(right)
        self.progress.grid(row=0, column=0, sticky="ew")
        self.log = LogPanel(right)
        self.log.grid(row=1, column=0, sticky="nsew", pady=(10, 0))
        self.grid_columnconfigure(2, weight=1, minsize=340)

        self.status = StatusBar(self)
        self.status.grid(row=1, column=0, columnspan=3, sticky="ew")

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.log.write("Escolha o modo e clique em Conectar.")
        self._refresh()

    # ------------------------------------------------------------------
    # Infraestrutura
    # ------------------------------------------------------------------
    def _refresh(self):
        self.controls.set_state(connected=self.rd is not None, busy=self.runner.busy)
        self.sensor_map.set_state(self.rd is not None and not self.runner.busy)
        self.cube3d.set_state(self.rd is not None)
        self.status.connection(self.rd is not None, self._mode_label)
        self.status.method(self.rd.solver.method if self.rd else "")

    def _start(self, label, fn, on_done=None, on_progress=None):
        """Dispara uma tarefa em segundo plano, com indicador e botões travados."""
        if not self.runner.run(fn, on_done=self._finish(on_done),
                               on_progress=on_progress, on_error=self._on_error):
            self.log.write("Aguarde a operação em andamento terminar.", "warn")
            return
        self.status.busy(label + "…")
        self._refresh()

    def _finish(self, on_done):
        def wrapper(result):
            self.status.busy(None)
            if on_done:
                on_done(result)
            self._refresh()
            self._flush_robot_queue()
        return wrapper

    def _on_error(self, exc, tb):
        self.status.busy(None)
        self.progress.finish(False)
        if self._robot_queue:
            self.log.write(f"{len(self._robot_queue)} movimento(s) do cubo 3D descartados: "
                           "o robô pode não estar no mesmo estado do 3D.", "warn")
            self._robot_queue = []
        if isinstance(exc, ProtocolError):
            self.log.write(f"Serial/conexão: {exc}. Confira o cabo e reconecte.", "err")
        elif isinstance(exc, SerialConnectionError):
            self.log.write(f"Conexão: {exc}", "err")
            self.log.write("Informe a porta no campo Porta (ex.: COM5) e tente de novo.", "warn")
        else:
            self.log.write(f"Erro inesperado: {exc}", "err")
            print(tb)
        self._refresh()

    def _single(self, label, call, after=None, key=None):
        """Etapa isolada: uma operação de uma etapa só."""
        self._chain(label, [(label, lambda _: call(), after, key)])

    def _chain(self, label, stages, on_done=None):
        """Roda etapas em sequência e para na primeira falha.

        stages: lista de (rótulo, função, após_sucesso, chave[, parcial]). A
        função recebe o resultado da etapa anterior; a chave identifica a etapa
        no histórico de tempos (None = sem estimativa). Se houver ``parcial``,
        a função recebe também um ``report(x)`` e cada x chega a ``parcial(x)``
        na thread da janela. O painel de andamento e o registro acompanham cada
        etapa ao vivo.
        """
        def work(report):
            prev = None
            for i, stage in enumerate(stages):
                report(("stage", i))
                fn = stage[1]
                if len(stage) > 4:
                    res = fn(prev, lambda x, i=i: report(("partial", i, x)))
                else:
                    res = fn(prev)
                report(("result", i, res))
                if not res.ok:
                    return res
                prev = res
            return prev

        def progress(item):
            i = item[1]
            if item[0] == "partial":
                stages[i][4](item[2])
                return
            if item[0] == "stage":
                self.progress.stage_started(i)
                self.status.busy(stages[i][0] + "…")
                return
            res = item[2]
            self.progress.stage_finished(i, res.ok)
            self.log.result(res)
            self._on_result(res)
            after = stages[i][2]
            if res.ok and after:
                after(res)

        def done(res):
            self.progress.finish(bool(res is not None and res.ok))
            if on_done:
                on_done(res)

        if self.runner.busy:
            self.log.write("Aguarde a operação em andamento terminar.", "warn")
            return
        mode = self.rd.mode if self.rd else "-"
        self.progress.start(label, [s[0] for s in stages],
                            [f"{mode}:{s[3]}" if s[3] else None for s in stages])
        if len(stages) > 1:
            self.log.write(f"{label}: iniciando.")
        self._start(label, work, on_done=done, on_progress=progress)

    # ------------------------------------------------------------------
    # Conexão
    # ------------------------------------------------------------------
    def on_connect(self):
        if self.rd is not None:
            self.rd.close()
            self.rd = None
            self._mode_label = ""
            self._robot_queue = []
            self.log.write("Desconectado.")
            self._refresh()
            return

        label = self.controls.mode.get()
        mode = S.MODES[label]
        if mode == Mode.REAL and not messagebox.askokcancel(
                "Modo Real", "No modo Real os motores do robô vão se mover.\nContinuar?"):
            return
        port = self.controls.port.get().strip() or None
        method = self.controls.method.get()

        def done(rd):
            self.rd = rd
            self._mode_label = label
            self.log.write(f"Conectado no modo {label}.", "ok")
            if mode == Mode.REAL:
                self.log.write("Com o cubo resolvido no HOME, rode 1 · Preparar.", "warn")

        self._start("Conectando", lambda report: Raiden(mode, port=port, method=method),
                    on_done=done)

    # ------------------------------------------------------------------
    # Fluxos (espelham Raiden.prepare / Raiden.solve_and_execute, etapa a etapa)
    # ------------------------------------------------------------------
    def on_prepare(self):
        rd = self.rd
        self._chain("Preparar", [
            ("Scan", lambda _: rd.scan(), None, "scan"),
            ("Calibração (c0)", lambda _: rd.calibrate(), None, "c0"),
            ("Calibração R/O (c1)", lambda _: rd.calibrate_ro(), None, "c1"),
        ])

    def on_solve_and_execute(self):
        rd = self.rd
        self._chain("Resolver e executar", [
            ("Lendo o cubo", lambda _: rd.sensor.read_for_solution(), self._show_state, "read"),
            ("Calculando a solução", lambda prev: rd.solve(prev.data),
             self._show_and_play_solution, "solve"),
            ("Executando", lambda _: rd.execute(), None, None),
        ])

    # ------------------------------------------------------------------
    # Etapas isoladas
    # ------------------------------------------------------------------
    def on_sense(self):
        self._single("Sensoriando", lambda: self.rd.sense(),
                     after=lambda r: r.ok and self._show_state(r), key="sense")

    def on_solve(self):
        if self._state is None:
            self.log.write("Nenhum estado lido. Sensorie antes.", "warn")
            return
        state = self._state
        self._single("Calculando a solução", lambda: self.rd.solve(state),
                     after=lambda r: r.ok and self._show_solution(r), key="solve")

    def on_execute(self):
        if not self._solution:
            self.log.write("Nenhuma solução para executar. Resolva antes.", "warn")
            return
        seq = self._solution["robot_sequence"]
        if self.runner.busy:
            self.log.write("Aguarde a operação em andamento terminar.", "warn")
            return
        self.cube3d.play(from_letters(seq), "solução em execução")
        self._single("Executando a solução", lambda: self.rd.execute(seq))

    def on_send_sequence(self):
        seq = self.controls.sequence.get().strip().upper()
        if not seq:
            self.log.write("Digite uma sequência de letras A–R.", "warn")
            return
        if self.runner.busy:
            self.log.write("Aguarde a operação em andamento terminar.", "warn")
            return
        if all("A" <= ch <= "R" for ch in seq):
            self.cube3d.play(from_letters(seq), f"sequência {seq}")
        self._single(f"Executando {seq}", lambda: self.rd.execute(seq))

    # ------------------------------------------------------------------
    # Configuração
    # ------------------------------------------------------------------
    def on_method(self, name):
        if self.rd is None:
            return
        self.log.result(self.rd.set_method(name))     # local, não usa a serial
        self._refresh()

    def on_speed_gap(self):
        speed = self.controls.speed.get().strip()
        gap = self.controls.gap.get().strip()
        if not speed and not gap:
            self.log.write("Preencha passo (µs) e/ou pausa (ms).", "warn")
            return
        if not (speed.isdigit() or not speed) or not (gap.isdigit() or not gap):
            self.log.write("Passo e pausa devem ser números inteiros.", "warn")
            return
        rd = self.rd
        stages = []
        if speed:
            stages.append(("Ajustando velocidade", lambda _: rd.set_speed(int(speed)), None, None))
        if gap:
            stages.append(("Ajustando pausa", lambda _: rd.set_gap(int(gap)), None, None))
        self._chain("Configuração de movimento", stages)

    # ------------------------------------------------------------------
    # Sensores (scan e leitura individual k_<ns>*)
    # ------------------------------------------------------------------
    def on_scan(self):
        self._single("Scan", lambda: self.rd.scan(), key="scan")

    def on_read_sensor(self, ns):
        if self.rd is None:
            self.log.write("Conecte antes de ler um sensor.", "warn")
            return
        tag = S.SENSORS[ns][0]
        self._single(f"Lendo sensor {tag}", lambda: self.rd.sensor.read_sensor(ns), key="k")

    def on_read_all(self):
        rd = self.rd
        n = len(S.SENSORS)

        def read_all(_, report):
            colors = []
            for ns in range(n):
                r = rd.sensor.read_sensor(ns)
                report(r)
                colors.append(r.data["color"])
            ok = all(c not in (None, "X") for c in colors)
            own = sum(1 for ns, c in enumerate(colors) if c == S.FACE_CENTER[S.SENSORS[ns][1]])
            bad = [S.SENSORS[ns][0] for ns, c in enumerate(colors) if c in (None, "X")]
            msg = f"{n} sensores lidos; {own}/{n} com a cor da própria face."
            if bad:
                msg += f" Leitura inválida: {', '.join(bad)}."
            return StepResult(ok, "read_all", data=colors, message=msg)

        self.sensor_map.clear_reads()
        self._chain("Ler todos os sensores",
                    [("Lendo os 12 sensores", read_all, None, "k_all", self._on_result)])

    def _on_result(self, res):
        """Atualiza o mapa dos sensores com resultados que trazem dados deles."""
        if res.step == "scan" and isinstance(res.data, list):
            self.sensor_map.set_scan(res.data)
            if not res.ok:
                self.tabs.set("Sensores")        # mostra qual sensor está mudo
        elif res.step == "read_sensor" and isinstance(res.data, dict):
            self.sensor_map.set_read(res.data["ns"], res.data["color"])

    # ------------------------------------------------------------------
    # Atualização da visualização
    # ------------------------------------------------------------------
    def _show_state(self, res):
        self._state = res.data
        self.cube.show(res.data, caption="Última leitura do robô.")
        self.cube3d.load_state(res.data, time.strftime("leitura do robô às %H:%M"))
        if self.tabs.get() == "Sensores":
            self.tabs.set("Estado do cubo")

    def _show_and_play_solution(self, res):
        self._show_solution(res)
        self.cube3d.play(res.data["solution"].split(), "solução em execução")

    # ------------------------------------------------------------------
    # Cubo 3D
    # ------------------------------------------------------------------
    def _on_tab(self):
        if self.tabs.get() == "Cubo 3D":
            self.cube3d.view.focus_set()

    def queue_robot_moves(self, moves):
        """Movimentos feitos no cubo 3D: vão ao robô em lote, um comando por vez."""
        if self.rd is None:
            return
        self._robot_queue.extend(moves)
        self._flush_robot_queue()

    def _flush_robot_queue(self):
        if not self._robot_queue or self.rd is None or self.runner.busy:
            return
        moves, self._robot_queue = self._robot_queue, []
        letters = to_letters(moves)
        rd = self.rd
        self._chain(f"Cubo 3D → robô ({len(moves)})",
                    [(f"Executando {' '.join(moves)}", lambda _: rd.execute(letters), None, None)])

    def _show_solution(self, res):
        self._solution = res.data
        self.solution.show(res.data, self.rd.solver.method)

    # ------------------------------------------------------------------
    def on_close(self):
        if self.runner.busy and not messagebox.askokcancel(
                "Operação em andamento",
                "O robô ainda está executando uma operação.\nFechar mesmo assim?"):
            return
        if self.rd is not None:
            self.rd.close()
        self.destroy()


def main():
    ctk.set_appearance_mode(S.APPEARANCE)
    ctk.set_default_color_theme(S.COLOR_THEME)
    RaidenApp().mainloop()
