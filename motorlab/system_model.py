"""System model for one AUTO batch.

Combines what EtherCAT reports directly (SDO objects, object dictionary)
with quantities that are not in the dictionary and are derived from the
measured runs of this batch. Every item says where its value came from;
a missing value is None with a reason, never a guess.
"""
from . import sequence

# Physical constants need torque or current feedback. The current PDO has
# neither, so these stay unknown and are reported as such.
NOT_DERIVABLE = (
    ("inertia", "慣性モーメント", "kg·m²"),
    ("friction", "摩擦トルク", "N·m"),
    ("torque_constant", "トルク定数", "N·m/A"),
    ("resistance", "巻線抵抗", "Ω"),
    ("inductance", "巻線インダクタンス", "H"),
    ("back_emf", "逆起電力定数", "V·s/rad"),
)
NO_TORQUE = "PDOにトルク・電流がないため算出不可"


def item(key, name, value, unit, source, detail=None):
    return dict(key=key, name=name, value=value, unit=unit, source=source, detail=detail)


def derive(batch, root, sdo_objects, rev, object_dictionary=None):
    out = []

    # 1. What EtherCAT reports directly.
    for address, entry in sorted((sdo_objects or {}).items()):
        value = entry.get("value")
        if value is None:
            value = entry.get("raw_number")
        out.append(item("sdo:" + address, entry.get("name") or address, value, entry.get("unit"),
                        "ethercat" if value is not None else "unknown",
                        f"SDO {address}" + ("" if value is not None else " 未取得")))
    if object_dictionary:
        out.append(item("object_dictionary", "オブジェクト辞書（全SDO）", object_dictionary.get("count"),
                        "entries", "ethercat" if object_dictionary.get("count") else "unknown",
                        object_dictionary.get("file") or object_dictionary.get("status")))

    # 2. Measured and derived by tests 03-13 of this batch.
    if batch.ctx:
        out.extend(sequence.model_items(batch.summaries, batch.ctx, item))

    inertia = getattr(batch, "load_estimate", None)
    for key, name, unit in NOT_DERIVABLE:
        if key == "inertia" and inertia:
            spread = inertia.get("spread_pct")
            out.append(item(key, name, float(f'{inertia["value_kg_m2"]:.4g}'), unit, "load_test",
                            "おもり試験（" + "・".join({"symmetric": "左右対称", "single": "片側"}[k] for k in inertia["from_stages"])
                            + "）から推定" + (f"、段間の差 {spread:.0f} %" if spread is not None else "") + "。load_model.json 参照"))
            continue
        out.append(item(key, name, None, unit, "not_derivable", NO_TORQUE))
    return out
