"""Pure-Python FDA (2020) basic static pharmacokinetic DDI models."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

PkStatus = Literal["COMPUTED", "EXPOSURE_UNQUANTIFIED", "INVALID_INPUT"]


class PkResult(BaseModel):
    """Typed output of a static pharmacokinetic DDI model."""

    flagged: bool | None
    value: float | None
    model: str
    status: PkStatus
    inputs_used: dict[str, float] = Field(default_factory=dict)


def reversible_systemic_r1(
    imax_u_um: float | None,
    ki_um: float | None,
    *,
    cutoff: float = 1.02,
) -> PkResult:
    """FDA (2020) Sec. III.B.2 systemic reversible inhibition: R1 = 1 + (Imax,u / Ki)."""
    if imax_u_um is None or ki_um is None:
        return PkResult(
            flagged=None,
            value=None,
            model="reversible_systemic_r1",
            status="EXPOSURE_UNQUANTIFIED",
        )
    if imax_u_um < 0 or ki_um <= 0:
        return PkResult(
            flagged=None,
            value=None,
            model="reversible_systemic_r1",
            status="INVALID_INPUT",
        )
    r1 = 1.0 + (imax_u_um / ki_um)
    return PkResult(
        flagged=r1 >= cutoff,
        value=r1,
        model="reversible_systemic_r1",
        status="COMPUTED",
        inputs_used={"imax_u_um": imax_u_um, "ki_um": ki_um, "cutoff": cutoff},
    )


def reversible_gut(
    *,
    ki_or_ic50_um: float | None,
    igut_um: float | None = None,
    dose_umol: float | None = None,
    target_type: Literal["CYP3A", "TRANSPORTER"] = "CYP3A",
    gut_volume_ml: float = 250.0,
    cyp3a_cutoff: float = 11.0,
    transporter_cutoff: float = 10.0,
) -> PkResult:
    """FDA (2020) Sec. III.B.2 / IV.A gut inhibition: Igut = dose / 250 mL."""
    model_name = "reversible_gut_cyp3a" if target_type == "CYP3A" else "reversible_gut_transporter"
    cutoff = cyp3a_cutoff if target_type == "CYP3A" else transporter_cutoff

    resolved_igut = igut_um
    if resolved_igut is None and dose_umol is not None:
        if gut_volume_ml <= 0:
            return PkResult(flagged=None, value=None, model=model_name, status="INVALID_INPUT")
        resolved_igut = dose_umol / (gut_volume_ml / 1000.0)

    if resolved_igut is None or ki_or_ic50_um is None:
        return PkResult(
            flagged=None,
            value=None,
            model=model_name,
            status="EXPOSURE_UNQUANTIFIED",
        )
    if resolved_igut < 0 or ki_or_ic50_um <= 0:
        return PkResult(
            flagged=None,
            value=None,
            model=model_name,
            status="INVALID_INPUT",
        )

    ratio = resolved_igut / ki_or_ic50_um
    return PkResult(
        flagged=ratio >= cutoff,
        value=ratio,
        model=model_name,
        status="COMPUTED",
        inputs_used={
            "igut_um": resolved_igut,
            "ki_or_ic50_um": ki_or_ic50_um,
            "cutoff": cutoff,
        },
    )


def time_dependent_inhibition_r2(
    imax_u_um: float | None,
    ki_tda_um: float | None,
    kinact_per_min: float | None,
    kdeg_per_min: float | None,
    *,
    imax_multiplier: float = 50.0,
    cutoff: float = 1.25,
) -> PkResult:
    """FDA (2020) Sec. III.B.2 TDI: R2 = (kobs + kdeg) / kdeg."""
    if imax_u_um is None or ki_tda_um is None or kinact_per_min is None or kdeg_per_min is None:
        return PkResult(
            flagged=None,
            value=None,
            model="time_dependent_inhibition_r2",
            status="EXPOSURE_UNQUANTIFIED",
        )
    if imax_u_um < 0 or ki_tda_um <= 0 or kinact_per_min < 0 or kdeg_per_min <= 0:
        return PkResult(
            flagged=None,
            value=None,
            model="time_dependent_inhibition_r2",
            status="INVALID_INPUT",
        )
    scaled_i = imax_multiplier * imax_u_um
    kobs = (kinact_per_min * scaled_i) / (ki_tda_um + scaled_i)
    r2 = (kobs + kdeg_per_min) / kdeg_per_min
    return PkResult(
        flagged=r2 >= cutoff,
        value=r2,
        model="time_dependent_inhibition_r2",
        status="COMPUTED",
        inputs_used={
            "imax_u_um": imax_u_um,
            "ki_tda_um": ki_tda_um,
            "kinact_per_min": kinact_per_min,
            "kdeg_per_min": kdeg_per_min,
            "cutoff": cutoff,
        },
    )


def induction_r3(
    imax_u_um: float | None,
    ec50_um: float | None,
    emax: float | None,
    *,
    d: float = 1.0,
    imax_multiplier: float = 10.0,
    cutoff: float = 0.8,
) -> PkResult:
    """FDA (2020) Sec. III.C.2 induction: R3 = 1 / (1 + d*Emax*10*Imax,u/(EC50 + 10*Imax,u))."""
    if imax_u_um is None or ec50_um is None or emax is None:
        return PkResult(
            flagged=None,
            value=None,
            model="induction_r3",
            status="EXPOSURE_UNQUANTIFIED",
        )
    if imax_u_um < 0 or ec50_um <= 0 or emax < 0 or d <= 0:
        return PkResult(
            flagged=None,
            value=None,
            model="induction_r3",
            status="INVALID_INPUT",
        )
    scaled_i = imax_multiplier * imax_u_um
    r3 = 1.0 / (1.0 + (d * emax * scaled_i) / (ec50_um + scaled_i))
    return PkResult(
        flagged=r3 <= cutoff,
        value=r3,
        model="induction_r3",
        status="COMPUTED",
        inputs_used={
            "imax_u_um": imax_u_um,
            "ec50_um": ec50_um,
            "emax": emax,
            "d": d,
            "cutoff": cutoff,
        },
    )
