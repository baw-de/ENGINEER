import contextlib
import io

import numpy as np
from fastapi import APIRouter
from matplotlib import pyplot as plt

from engineer import EngineerInputError, FlapGate, Labyrinth, UW_interpolation, operational_model

try:
    # Works when imported as server.app.routes.*
    from server.app.routes.utils.api_errors import api_error_helper
    from server.app.routes.utils.plot_helpers import capture_current_figure_svg_bytes, store_plot_svg_bytes
except ModuleNotFoundError:
    # Fallback for flatter package layouts.
    from .utils.api_errors import api_error_helper
    from .utils.plot_helpers import capture_current_figure_svg_bytes, store_plot_svg_bytes
from ..schemas import InterpolationRequest, InterpolationResult, OperationalModelRequest, OperationalModelResult, OperationalPoint

router = APIRouter()


@router.post("/interpolation", response_model=InterpolationResult)
def interpolate_downstream_water_level(req: InterpolationRequest) -> InterpolationResult:
    captured_output = io.StringIO()
    discharge_vector = np.array(req.discharge_vector, dtype=float)
    downstream_water_level_vector = np.array(req.downstream_water_level_vector, dtype=float)
    q_con = np.arange(0.1, np.max(discharge_vector) + req.interpolation_stepsize, req.interpolation_stepsize)

    try:
        with contextlib.redirect_stdout(captured_output):
            UW_interpolation(
                discharge_vector,
                downstream_water_level_vector,
                req.interpolation_method,
                Q_con=q_con,
                path="",
                show_plot=False,
                save_plot=False,
            )
            store_plot_svg_bytes("interpolation", capture_current_figure_svg_bytes())
    except EngineerInputError as exc:
        raise api_error_helper(422, "input_invalid", "Interpolation input is invalid.", exc.messages) from exc
    finally:
        plt.close("all")

    warnings = []
    for line in captured_output.getvalue().strip().splitlines():
        if line.startswith("[UW_interpolation]"):
            warning = line.split("] ", 1)[-1]
            warning = warning.partition(". ")[-1]
            warnings.append(warning)

    return InterpolationResult(plot_id="interpolation", warnings=list(set(warnings)) or None)


@router.post("", response_model=OperationalModelResult)
def compute_operational_model(req: OperationalModelRequest) -> OperationalModelResult:
    # Capture warnings printed during computation
    captured_output = io.StringIO()

    try:
        with contextlib.redirect_stdout(captured_output):
            labyrinth = None
            if req.weir_variant != "flap_only":
                labyrinth = Labyrinth(
                    bottom_level=req.bottom_level,
                    downstream_water_level=req.downstream_water_level,
                    discharge=req.discharge,
                    labyrinth_width=req.labyrinth_width,
                    labyrinth_height=req.labyrinth_height,
                    labyrinth_length=req.labyrinth_length,
                    labyrinth_key_angle=req.labyrinth_key_angle,
                    D=req.D,
                    show_errors=True,
                    show_geometry=False,
                    show_results=False,
                    path="",
                )

            flap_gate = None
            if req.weir_variant in ("with_flap", "flap_only"):
                flap_gate = FlapGate(
                    bottom_level=req.flap_gate_bottom_level,
                    downstream_water_level=req.flap_gate_downstream_water_level,
                    discharge=req.flap_gate_discharge,
                    flap_gate_width=req.flap_gate_width,
                    flap_gate_height=req.flap_gate_height,
                    flap_gate_angle=req.flap_gate_angle,
                    show_errors=True,  # Enable warnings to be captured
                )

            # Convert vectors to NumPy arrays to match the expectations of the core ENGINEER library
            discharge_vector = np.array(req.discharge_vector, dtype=float)
            downstream_water_level_vector = np.array(req.downstream_water_level_vector, dtype=float)

            # Run the operational model with labyrinth and flap gate objects + input parameters (vector, interpolation method, etc.)
            results_df, results_events_df = operational_model(
                labyrinth_object=labyrinth,
                discharge_vector=discharge_vector,
                downstream_water_level_vector=downstream_water_level_vector,
                interpolation_method=req.interpolation_method,
                interpolation_stepsize=req.interpolation_stepsize,
                flap_gate_opject=flap_gate,
                design_upstream_water_level=req.design_upstream_water_level,
                max_flap_gate_angle=req.max_flap_gate_angle,
                min_flap_gate_angle=req.min_flap_gate_angle,
                fish_body_height=req.fish_body_height,
                show_plot=False,
                save_plot=False,
                path="",
                include_flap_gate=req.weir_variant == "with_flap",
            )

            # Keep latest operational plot so frontend can request it via /api/plots/operational.
            store_plot_svg_bytes("operational", capture_current_figure_svg_bytes())
    except EngineerInputError as exc:
        # Explicitly surface detailed validation messages coming from the ENGINEER core
        raise api_error_helper(422, "input_invalid", "Operational model input is invalid.", exc.messages) from exc
    finally:
        plt.close("all")

    # Parse captured warnings (only unique warnings)
    warnings = []
    for line in captured_output.getvalue().strip().split("\n"):
        if line.startswith("[Labyrinth]") or line.startswith("[FlapGate]") or line.startswith("[UW_interpolation]") or line.startswith("[Operational]"):
            warning_message = line.split(": ", 1)[1] if ": " in line else line
            warnings.append(warning_message)

    # Remove duplicates
    warnings = list(set(warnings))
    warnings = warnings or None

    def df_to_points(df):
        points = []
        for row in df.to_dict(orient="records"):
            labyrinth_head = None
            labyrinth_discharge = None
            if req.weir_variant != "flap_only":
                labyrinth_head = row.get("hu_labyrinth")
                if labyrinth_head is None:
                    labyrinth_head = row.get("Oberfallhöhe")
                labyrinth_discharge = row.get("Labyrinth Q")
                if labyrinth_discharge is None and req.weir_variant == "standalone":
                    labyrinth_discharge = row.get("Abfluss")
            flap_gate_head = row.get("hu_klappe")

            point = OperationalPoint(
                discharge=row.get("Abfluss"),
                downstream_water_level=row.get("UW"),
                upstream_water_level=row.get("OW"),
                labyrinth_head_over_crest=labyrinth_head,
                flap_gate_head_over_crest=flap_gate_head,
                labyrinth_discharge=labyrinth_discharge,
                flap_gate_discharge=row.get("Klappe Q"),
                flap_gate_angle=row.get("Klappe winkel"),
            )
            points.append(point)
        return points

    return OperationalModelResult(results=df_to_points(results_df), results_events=df_to_points(results_events_df), warnings=warnings)
