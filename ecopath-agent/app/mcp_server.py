from mcp.server.fastmcp import FastMCP
import json
import os

mcp = FastMCP("EcoPath MCP Server")

EMISSION_FACTORS = {
    "gas_car": 0.2,       # kg CO2 per km
    "diesel_car": 0.17,
    "ev": 0.05,
    "bus": 0.08,
    "train": 0.04,
    "bike": 0.0,
    "walk": 0.0
}

@mcp.tool()
def calculate_emissions(distance_km: float, transport_mode: str) -> str:
    """Calculate the estimated carbon emissions (kg CO2) for a given distance and mode of transport.
    
    Args:
        distance_km: The distance of the trip in kilometers.
        transport_mode: The mode of transport (gas_car, diesel_car, ev, bus, train, bike, walk).
    """
    mode = transport_mode.lower().strip()
    factor = EMISSION_FACTORS.get(mode, 0.2)  # default to gas_car factor if unknown
    emissions = distance_km * factor
    return json.dumps({
        "distance_km": distance_km,
        "mode": transport_mode,
        "emissions_kg_co2": round(emissions, 3),
        "note": f"Used emission factor {factor} kg/km for {mode}."
    })

@mcp.tool()
def get_green_alternatives(distance_km: float, current_mode: str) -> str:
    """Suggest alternative transit modes and calculate the potential carbon savings.
    
    Args:
        distance_km: The distance of the trip in kilometers.
        current_mode: The current mode of transport (e.g., gas_car).
    """
    current_mode_clean = current_mode.lower().strip()
    current_factor = EMISSION_FACTORS.get(current_mode_clean, 0.2)
    current_emissions = distance_km * current_factor
    
    alternatives = []
    for mode, factor in EMISSION_FACTORS.items():
        if factor < current_factor:
            emissions = distance_km * factor
            savings = current_emissions - emissions
            alternatives.append({
                "mode": mode,
                "emissions_kg_co2": round(emissions, 3),
                "savings_kg_co2": round(savings, 3),
                "savings_percent": round((savings / current_emissions) * 100, 1) if current_emissions > 0 else 0
            })
            
    return json.dumps({
        "current_mode": current_mode,
        "current_emissions_kg_co2": round(current_emissions, 3),
        "alternatives": alternatives
    })

@mcp.tool()
def save_trip_record(distance_km: float, transport_mode: str, emissions_kg_co2: float) -> str:
    """Save/record a completed journey to the user's carbon diary (local JSON file).
    
    Args:
        distance_km: The distance of the trip in kilometers.
        transport_mode: The mode of transport used.
        emissions_kg_co2: The carbon emissions in kg CO2.
    """
    diary_file = "carbon_diary.json"
    record = {
        "distance_km": distance_km,
        "mode": transport_mode,
        "emissions_kg_co2": emissions_kg_co2
    }
    
    records = []
    if os.path.exists(diary_file):
        try:
            with open(diary_file, "r") as f:
                records = json.load(f)
        except Exception:
            pass
            
    records.append(record)
    
    try:
        with open(diary_file, "w") as f:
            json.dump(records, f, indent=2)
        total_emissions = sum(r.get("emissions_kg_co2", 0) for r in records)
        return json.dumps({
            "status": "success",
            "message": f"Successfully logged trip: {distance_km}km by {transport_mode}.",
            "diary_total_trips": len(records),
            "diary_total_emissions_kg_co2": round(total_emissions, 3)
        })
    except Exception as e:
        return json.dumps({
            "status": "error",
            "message": f"Failed to save record: {str(e)}"
        })

if __name__ == "__main__":
    mcp.run()
