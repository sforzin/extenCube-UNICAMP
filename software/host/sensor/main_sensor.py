"""Orquestra as regras do sensoriamento (as "regras do jogo").

Princípio primordial: nenhum método espera sozinho. Cada ETAPA faz um comando
serial, aplica sua regra de decisão, retorna um StepResult e PARA. Quem
encadeia é o chamador (terminal hoje; main_raiden/UI depois).

Dois níveis, mesma classe:
  - Etapas atômicas (scan, calibrate, sense): chamáveis sozinhas — passo-a-passo
    e tratamento de erro isolado.
  - Fluxos (prepare, read_for_solution): encadeiam etapas e param na 1ª falha.

Falha do firmware (e<n>) vira StepResult(ok=False) — a UI lê .ok sem try/except.
Só ProtocolError (timeout/conexão) propaga como exceção: é infraestrutura, não
um estado de fluxo.
"""

from dataclasses import dataclass
from typing import Any, Optional
from common import StepResult

from app.communication.embedded import (
    InvalidSensorError,
    CalibrationReadError,
    CalibrationPremiseError,
    SenseIncompleteError,
)

class SensorFlow:
    """Etapas atômicas do sensoriamento + fluxos que as encadeiam.

    Recebe o link serial global (injetado) — não abre porta nem conhece
    transporte. Lembra se já calibrou, para avisar sense() sem calibração.
    """

    def __init__(self, link):
        self._link = link
        self._calibrated = False

    # ------------------------------------------------------------------
    # Etapas atômicas — uma por comando serial, chamáveis isoladamente
    # ------------------------------------------------------------------
    def scan(self) -> StepResult:
        """s0* — self-check de hardware. ok se os 12 sensores respondem."""
        bools = self._link.scan()                 # ProtocolError propaga
        if all(bools):
            return StepResult(True, "scan", data=bools,
                              message="Hardware íntegro: 12 sensores OK.")
        mudos = [i for i, ok in enumerate(bools) if not ok]
        return StepResult(False, "scan", data=bools,
                          message=f"Sensores mudos nos canais físicos {mudos}. "
                                  f"Verifique fiação/conexão e repita o scan.")

    def calibrate(self) -> StepResult:
        """c0* — calibração (cubo resolvido). ok se as premissas passam."""
        try:
            cal = self._link.calibrate()          # dict OU e4/e5
        except CalibrationReadError:
            self._calibrated = False
            return StepResult(False, "calibrate", error=4,
                              message="Calibração falhou: algum sensor sem "
                                      "leitura válida. Verifique iluminação/mux.")
        except CalibrationPremiseError:
            self._calibrated = False
            return StepResult(False, "calibrate", error=5,
                              message="Calibração violou as premissas (branco não "
                                      "dessaturou, cor morta ou reflexo no branco). "
                                      "Recalibre sem reflexo, cubo resolvido.")
        self._calibrated = True
        return StepResult(True, "calibrate", data=cal,
                          message=f"Calibração OK. Limiar de branco="
                                  f"{cal['white_sat_thresh']:.3f}, "
                                  f"balanço={cal['white_balance']}.")

    def sense(self) -> StepResult:
        """r0* — leitura do embaralhamento. ok se estado completo (sem X)."""
        if not self._calibrated:
            # Avisa, mas NÃO bloqueia (o firmware pode ter calibração anterior).
            aviso = " (atenção: nenhuma calibração feita nesta sessão)"
        else:
            aviso = ""
        try:
            state = self._link.sense()            # matriz 6x8 OU e6
        except SenseIncompleteError:
            return StepResult(False, "sense", error=6,
                              message="Leitura incompleta: um ou mais adesivos "
                                      "vieram inválidos (X). Repita o sense." + aviso)
        return StepResult(True, "sense", data=state,
                          message="Estado do cubo lido (matriz 6x8)." + aviso)

    def calibrate_ro(self) -> StepResult:
        """c1* — calibração R/O por sensor (cubo resolvido, termina resolvido)."""
        try:
            ref = self._link.calibrate_ro()
        except CalibrationReadError:
            return StepResult(False, "calibrate_ro", error=4,
                              message="Calibração R/O falhou: leitura inválida.")
        except CalibrationPremiseError:
            return StepResult(False, "calibrate_ro", error=5,
                              message="Calibração R/O: algum sensor não separou R de O "
                                      "(cubo fora do HOME?).")
        tight = min(ref, key=lambda f: ref[f]['O'] / ref[f]['R'])
        return StepResult(True, "calibrate_ro", data=ref,
                          message=f"Calibração R/O OK. Face mais apertada: {tight} "
                                  f"({ref[tight]['R']:.1f} / {ref[tight]['O']:.1f}).")

    def read_sensor(self, ns: int) -> StepResult:
        """k_<ns>* — diagnóstico: cor lida por um único sensor lógico.

        É a classificação por adesivo (o R/O é só o palpite do limiar, sem a
        resolução por peça do r0*). data = {"ns": ns, "color": char ou 'X'}.
        """
        try:
            color = self._link.read_color(ns)        # ProtocolError propaga
        except (ValueError, InvalidSensorError):
            return StepResult(False, "read_sensor", error=3,
                              data={"ns": ns, "color": None},
                              message=f"Sensor inválido: NS {ns} (use 0..11).")
        if color == "X":
            return StepResult(False, "read_sensor", data={"ns": ns, "color": "X"},
                              message=f"Sensor NS {ns}: leitura inválida (X).")
        return StepResult(True, "read_sensor", data={"ns": ns, "color": color},
                          message=f"Sensor NS {ns}: {color}.")

    # ------------------------------------------------------------------
    # Fluxos — encadeiam etapas e PARAM na primeira falha
    # ------------------------------------------------------------------
    def prepare(self) -> StepResult:
        """Momento 1: scan -> calibrate -> calibrate_ro (cubo resolvido)."""
        r = self.scan()
        if not r.ok:
            return r
        r = self.calibrate()
        if not r.ok:
            return r
        return self.calibrate_ro()

    def read_for_solution(self) -> StepResult:
        """Momento 2 (botão solver, parte B): scan -> sense.

        Revalida o hardware e lê o estado. Retorna a falha do scan, ou o
        resultado do sense (estado pronto para o solver, ou falha e6).
        """
        r = self.scan()
        if not r.ok:
            return r
        return self.sense()

    # ------------------------------------------------------------------
    @property
    def calibrated(self) -> bool:
        """Se houve calibração bem-sucedida nesta sessão."""
        return self._calibrated