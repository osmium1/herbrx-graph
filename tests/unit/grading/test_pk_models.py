"""Worked-example and boundary tests for FDA (2020) basic static PK DDI models."""

from __future__ import annotations

import pytest

from herbrx.grading.pk_models import (
    induction_r3,
    reversible_gut,
    reversible_systemic_r1,
    time_dependent_inhibition_r2,
)


def test_reversible_systemic_r1_worked_examples() -> None:
    """Hand-computed R1 = 1 + (Imax,u / Ki), cutoff >= 1.02:
    1) Imax,u=0.02, Ki=1.0 -> 1 + 0.02/1.0 = 1.02 (exact boundary -> flagged True)
    2) Imax,u=0.0199, Ki=1.0 -> 1 + 0.0199 = 1.0199 (< 1.02 -> flagged False)
    3) Imax,u=0.0201, Ki=1.0 -> 1 + 0.0201 = 1.0201 (>= 1.02 -> flagged True)
    4) Imax,u=0.5, Ki=2.0 -> 1 + 0.5/2.0 = 1.25 (flagged True)
    5) Imax,u=0.0, Ki=5.0 -> 1 + 0.0 = 1.0 (flagged False)
    6) Imax,u=1.5, Ki=0.5 -> 1 + 1.5/0.5 = 4.0 (flagged True)
    """
    cases = [
        (0.02, 1.0, 1.02, True),
        (0.0199, 1.0, 1.0199, False),
        (0.0201, 1.0, 1.0201, True),
        (0.5, 2.0, 1.25, True),
        (0.0, 5.0, 1.0, False),
        (1.5, 0.5, 4.0, True),
    ]
    for imax, ki, expected_val, expected_flag in cases:
        res = reversible_systemic_r1(imax, ki)
        assert res.status == "COMPUTED"
        assert res.value == pytest.approx(expected_val, rel=1e-9)
        assert res.flagged is expected_flag


def test_reversible_gut_worked_examples() -> None:
    """Hand-computed Igut = dose_umol / 0.25 L, ratio = Igut / Ki (CYP3A >= 11, P-gp >= 10):
    1) CYP3A: dose=2.75 umol -> Igut=11.0 uM, Ki=1.0 uM -> 11.0/1.0 = 11.0 (boundary -> True)
    2) CYP3A: dose=2.7475 umol -> Igut=10.99 uM, Ki=1.0 uM -> 10.99 (< 11 -> False)
    3) CYP3A: igut=11.01 uM, Ki=1.0 uM -> 11.01 (>= 11 -> True)
    4) TRANSPORTER: igut=10.0 uM, IC50=1.0 uM -> 10.0 (boundary -> True)
    5) TRANSPORTER: igut=9.99 uM, IC50=1.0 uM -> 9.99 (< 10 -> False)
    6) TRANSPORTER: dose=5.0 umol -> Igut=20.0 uM, IC50=0.5 uM -> 40.0 (True)
    """
    r1 = reversible_gut(dose_umol=2.75, ki_or_ic50_um=1.0, target_type="CYP3A")
    assert r1.value == pytest.approx(11.0) and r1.flagged is True

    r2 = reversible_gut(dose_umol=2.7475, ki_or_ic50_um=1.0, target_type="CYP3A")
    assert r2.value == pytest.approx(10.99) and r2.flagged is False

    r3 = reversible_gut(igut_um=11.01, ki_or_ic50_um=1.0, target_type="CYP3A")
    assert r3.value == pytest.approx(11.01) and r3.flagged is True

    r4 = reversible_gut(igut_um=10.0, ki_or_ic50_um=1.0, target_type="TRANSPORTER")
    assert r4.value == pytest.approx(10.0) and r4.flagged is True

    r5 = reversible_gut(igut_um=9.99, ki_or_ic50_um=1.0, target_type="TRANSPORTER")
    assert r5.value == pytest.approx(9.99) and r5.flagged is False

    r6 = reversible_gut(dose_umol=5.0, ki_or_ic50_um=0.5, target_type="TRANSPORTER")
    assert r6.value == pytest.approx(40.0) and r6.flagged is True


def test_tdi_r2_worked_examples() -> None:
    """Hand-computed R2 = (kobs + kdeg) / kdeg, kobs = (kinact * 50 * Imax,u) / (KI + 50 * Imax,u):
    1) Imax,u=0.02, KI=1.0 -> 50*I=1.0; kinact=0.0005, kdeg=0.001 -> kobs=0.00025 -> R2=1.25 (True)
    2) Imax,u=0.02, KI=1.0, kinact=0.00048, kdeg=0.001 -> kobs=0.00024 -> R2=1.24 (< 1.25 -> False)
    3) Imax,u=0.02, KI=1.0, kinact=0.00052, kdeg=0.001 -> kobs=0.00026 -> R2=1.26 (>= 1.25 -> True)
    4) Imax,u=0.1, KI=5.0 -> 50*I=5.0; kinact=0.02, kdeg=0.0005 -> kobs=0.01 -> R2=21.0 (True)
    5) Imax,u=0.0, KI=1.0, kinact=0.05, kdeg=0.0005 -> kobs=0.0 -> R2=1.0 (False)
    6) Imax,u=0.04, KI=2.0 -> 50*I=2.0; kinact=0.001, kdeg=0.0005 -> kobs=0.0005 -> R2=2.0 (True)
    """
    cases = [
        (0.02, 1.0, 0.0005, 0.001, 1.25, True),
        (0.02, 1.0, 0.00048, 0.001, 1.24, False),
        (0.02, 1.0, 0.00052, 0.001, 1.26, True),
        (0.1, 5.0, 0.02, 0.0005, 21.0, True),
        (0.0, 1.0, 0.05, 0.0005, 1.0, False),
        (0.04, 2.0, 0.001, 0.0005, 2.0, True),
    ]
    for imax, ki_tda, kinact, kdeg, expected_val, expected_flag in cases:
        res = time_dependent_inhibition_r2(imax, ki_tda, kinact, kdeg)
        assert res.status == "COMPUTED"
        assert res.value == pytest.approx(expected_val, rel=1e-9)
        assert res.flagged is expected_flag


def test_induction_r3_worked_examples() -> None:
    """Hand-computed R3 = 1 / (1 + d * Emax * 10 * Imax,u / (EC50 + 10 * Imax,u)), cutoff <= 0.8:
    1) Imax,u=0.1, EC50=1.0 -> 10*I=1.0; Emax=0.5 -> den=1+0.5*0.5=1.25 -> R3=0.8 (boundary -> True)
    2) Imax,u=0.1, EC50=1.0, Emax=0.45 -> den=1.225 -> R3=1/1.225=0.8163265 (> 0.8 -> False)
    3) Imax,u=0.1, EC50=1.0, Emax=0.6 -> den=1.3 -> R3=1/1.3=0.7692308 (<= 0.8 -> True)
    4) Imax,u=0.0, EC50=1.0, Emax=10.0 -> R3=1.0 (False)
    5) Imax,u=1.0, EC50=10.0 -> 10*I=10.0; Emax=2.0 -> den=1+2*0.5=2.0 -> R3=0.5 (True)
    6) Imax,u=0.5, EC50=5.0 -> 10*I=5.0; Emax=4.0 -> den=1+4*0.5=3.0 -> R3=1/3=0.3333333 (True)
    """
    cases = [
        (0.1, 1.0, 0.5, 0.8, True),
        (0.1, 1.0, 0.45, 1.0 / 1.225, False),
        (0.1, 1.0, 0.6, 1.0 / 1.3, True),
        (0.0, 1.0, 10.0, 1.0, False),
        (1.0, 10.0, 2.0, 0.5, True),
        (0.5, 5.0, 4.0, 1.0 / 3.0, True),
    ]
    for imax, ec50, emax, expected_val, expected_flag in cases:
        res = induction_r3(imax, ec50, emax)
        assert res.status == "COMPUTED"
        assert res.value == pytest.approx(expected_val, rel=1e-9)
        assert res.flagged is expected_flag


def test_missing_parameters_return_exposure_unquantified() -> None:
    for res in (
        reversible_systemic_r1(None, 1.0),
        reversible_systemic_r1(0.1, None),
        reversible_gut(dose_umol=None, ki_or_ic50_um=1.0),
        reversible_gut(igut_um=10.0, ki_or_ic50_um=None),
        time_dependent_inhibition_r2(None, 1.0, 0.01, 0.0003),
        time_dependent_inhibition_r2(0.1, 1.0, 0.01, None),
        induction_r3(None, 1.0, 2.0),
        induction_r3(0.1, 1.0, None),
    ):
        assert res.status == "EXPOSURE_UNQUANTIFIED"
        assert res.flagged is None
        assert res.value is None


def test_invalid_inputs_return_invalid_input() -> None:
    assert reversible_systemic_r1(0.1, 0.0).status == "INVALID_INPUT"
    assert reversible_gut(igut_um=-1.0, ki_or_ic50_um=1.0).status == "INVALID_INPUT"
    assert time_dependent_inhibition_r2(0.1, 0.0, 0.01, 0.001).status == "INVALID_INPUT"
    assert induction_r3(0.1, 0.0, 1.0).status == "INVALID_INPUT"
