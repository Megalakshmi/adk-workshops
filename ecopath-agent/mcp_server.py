"""
Standalone EcoPath MCP Server — must NOT import from app package.
Run as: uv run python mcp_server.py
"""
from mcp.server.fastmcp import FastMCP
import json
import os

mcp = FastMCP("EcoPath MCP Server")

EMISSION_FACTORS = {
    "gas_car":    0.20,
    "diesel_car": 0.17,
    "ev":         0.05,
    "bus":        0.08,
    "train":      0.04,
    "bike":       0.00,
    "walk":       0.00,
}


@mcp.tool()
def calculate_emissions(distance_km: float, transport_mode: str) -> str:
    """Calculate estimated carbon emissions (kg CO2) for a trip.

    Args:
        distance_km: Distance of the trip in kilometres.
        transport_mode: Mode of transport — one of: gas_car, diesel_car, ev, bus, train, bike, walk.
    """
    mode = transport_mode.lower().strip().replace(" ", "_")
    factor = EMISSION_FACTORS.get(mode, EMISSION_FACTORS["gas_car"])
    emissions = round(distance_km * factor, 3)
    return json.dumps({
        "distance_km": distance_km,
        "mode": transport_mode,
        "emissions_kg_co2": emissions,
        "emission_factor_kg_per_km": factor,
    })


@mcp.tool()
def get_green_alternatives(distance_km: float, current_mode: str) -> str:
    """Suggest greener transit alternatives and calculate carbon savings.

    Args:
        distance_km: Distance of the trip in kilometres.
        current_mode: Current transport mode (e.g. gas_car).
    """
    current_clean = current_mode.lower().strip().replace(" ", "_")
    current_factor = EMISSION_FACTORS.get(current_clean, EMISSION_FACTORS["gas_car"])
    current_emissions = round(distance_km * current_factor, 3)

    alternatives = []
    for mode, factor in EMISSION_FACTORS.items():
        if factor < current_factor:
            em = round(distance_km * factor, 3)
            saving = round(current_emissions - em, 3)
            pct = round((saving / current_emissions * 100), 1) if current_emissions else 0
            alternatives.append({
                "mode": mode,
                "emissions_kg_co2": em,
                "savings_kg_co2": saving,
                "savings_percent": pct,
            })
    # Sort by savings descending
    alternatives.sort(key=lambda x: x["savings_percent"], reverse=True)

    return json.dumps({
        "current_mode": current_mode,
        "current_emissions_kg_co2": current_emissions,
        "alternatives": alternatives,
    })


@mcp.tool()
def save_trip_record(distance_km: float, transport_mode: str, emissions_kg_co2: float) -> str:
    """Save a completed journey to the user's carbon diary (carbon_diary.json).

    Args:
        distance_km: Distance of the trip in kilometres.
        transport_mode: Mode of transport used.
        emissions_kg_co2: Carbon emissions for the trip in kg CO2.
    """
    diary_file = "carbon_diary.json"
    record = {
        "distance_km": distance_km,
        "mode": transport_mode,
        "emissions_kg_co2": emissions_kg_co2,
    }

    records = []
    if os.path.exists(diary_file):
        try:
            with open(diary_file, "r") as f:
                records = json.load(f)
        except Exception:
            records = []

    records.append(record)
    try:
        with open(diary_file, "w") as f:
            json.dump(records, f, indent=2)
        total = round(sum(r.get("emissions_kg_co2", 0) for r in records), 3)
        return json.dumps({
            "status": "success",
            "message": f"Trip logged: {distance_km} km by {transport_mode}.",
            "total_trips": len(records),
            "total_emissions_kg_co2": total,
        })
    except Exception as e:
        return json.dumps({"status": "error", "message": str(e)})


if __name__ == "__main__":
    mcp.run()
