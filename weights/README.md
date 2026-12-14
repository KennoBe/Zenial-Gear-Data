# Classes and weights

`classes.json` holds, per class, what it can wear and how its builds value stats. It is copied into `data/gear.json` as `classes`.
The level-60 weights (`max`) follow the WoW Forever simulators SixtySim (WoWSims Forever) and MythicSim as of December 2026, converted to the units below; hit uses values measured below the hit cap (wowhandbook.com where the simulated gear was at the cap). Weapon DPS, stamina, armor, health and the survival stats of tanks stay a rule of thumb, and so do the weights below level 60 (`lv`). Everybody may correct them with a change to this file.

| key | meaning |
|---|---|
| `mask` | class bit |
| `armor` | armor subclass -> level from which it can be worn (1 cloth, 2 leather, 3 mail, 4 plate, 6 shield, 7 libram, 8 idol, 9 totem) |
| `weapons` | weapon subclasses |
| `dual` | level from which two weapons can be worn; missing if only a talent allows it |
| `builds[].id`, `n`, `de` | build and its name |
| `builds[].tree` | talent tree 1-3 |
| `builds[].hands` | what the build holds: `2h`, `dual` (two weapons), `shield`, `off` (held in off-hand) |
| `builds[].pref` | weapon subclass -> factor for weapon damage in the main hand |
| `builds[].guide` | path of the class guide on Wowhead |
| `builds[].def` | 1 = used while no talents are known |
| `builds[].lv`, `builds[].max` | weights below and at level 60 |

Weights use the stat keys of the items (`hit`, `crit`, `dodge`, `parry`, `block` per percent, `wskill` per point with the weapon in use) plus
`dps`, `odps`, `rdps` (damage per second of main hand, off hand, ranged weapon) and `ar` (armor). Fighters measure in attack power, casters in spell power, healers in healing.
