# T-802: гибрид «анкета → трекер» против M2 на dev — 2026-12-31-polza-hybrid

Правило записано до запуска (`evals/validity/hybrid-protocol.md`), считает код (`reqgraph_evals.hybrid`). Dev — направление, не вывод.

**Итог: неразличимы** — разность в пределах шума или знак не один во всех сценариях. Что это значит: выигрыша у гибрида на этих данных нет; M2 остаётся (один режим проще).

Пар: 9. Упали: HY 0, M2 0. Запасная модель: HY 0, M2 0. Остановлены бюджетом прогона: HY 0, M2 1.

| Метрика | HY | M2 | HY − M2, п. п. | шум (2 SE), п. п. | по сценариям | по характерам |
|---|---|---|---|---|---|---|
| **recall_k30** (решает) | 68,4% | 64,4% | +3,9 | ±7,9 | dev-01 +8,0, dev-02 -1,0, dev-03 +4,8 | contradictory +0,3, cooperative -5,7, vague +17,2 |
| recall_k12 | 43,5% | 43,6% | -0,1 | ±5,1 | dev-01 +4,0, dev-02 -3,0, dev-03 -1,4 | contradictory +2,3, cooperative -6,4, vague +3,7 |
| recall_k20 | 60,2% | 55,9% | +4,4 | ±6,8 | dev-01 +8,0, dev-02 +1,0, dev-03 +4,1 | contradictory +3,0, cooperative -0,3, vague +10,3 |
| recall | 68,4% | 64,4% | +3,9 | ±7,9 | dev-01 +8,0, dev-02 -1,0, dev-03 +4,8 | contradictory +0,3, cooperative -5,7, vague +17,2 |
| soundness | 100,0% | 100,0% | +0,0 | ±0,0 | dev-01 +0,0, dev-02 +0,0, dev-03 +0,0 | contradictory +0,0, cooperative +0,0, vague +0,0 |
| ambiguity | 7,1% | 7,3% | -0,2 | ±3,4 | dev-01 +0,4, dev-02 +3,0, dev-03 -3,9 | contradictory +0,9, cooperative +0,6, vague -2,1 |
| validity | 100,0% | 100,0% | +0,0 | ±0,0 | dev-01 +0,0, dev-02 +0,0, dev-03 +0,0 | contradictory +0,0, cooperative +0,0, vague +0,0 |

Цена за прогон по results.csv: HY $0.1267, M2 $0.1250. Вопросов в среднем: HY 29.9, M2 29.7.
