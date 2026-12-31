# T-806: где теряются требования расплывчатого заказчика — сохранённые dev-прогоны

Без новых вызовов: диалоги и пары судьи прогонов в main. Посчитано `python -m reqgraph_evals.vague` (команда — в конце). Требования — скрытые вне брифа; «записано» — лучшая пара судьи: полностью, частично, нет.

| Прогон | Метод | Характер | Требований | Не рассказано | Только в общих словах | Рассказано полностью | из них записано полностью | частично | нет |
|---|---|---|---|---|---|---|---|---|---|
| dev-shared 24.12 | B2 | contradictory | 107 | 53% | 0% | 47% | 52% | 26% | 22% |
| dev-shared 24.12 | B2 | cooperative | 107 | 37% | 0% | 63% | 85% | 7% | 7% |
| dev-shared 24.12 | B2 | vague | 107 | 43% | 31% | 26% | 68% | 29% | 4% |
| dev-shared 24.12 | B3 | contradictory | 107 | 34% | 0% | 66% | 82% | 15% | 3% |
| dev-shared 24.12 | B3 | cooperative | 107 | 29% | 0% | 71% | 91% | 9% | 0% |
| dev-shared 24.12 | B3 | vague | 107 | 36% | 50% | 14% | 93% | 7% | 0% |
| dev-shared 24.12 | M1 | contradictory | 107 | 40% | 0% | 60% | 78% | 12% | 9% |
| dev-shared 24.12 | M1 | cooperative | 107 | 36% | 0% | 64% | 77% | 16% | 7% |
| dev-shared 24.12 | M1 | vague | 107 | 36% | 17% | 48% | 51% | 39% | 10% |
| dev-shared 24.12 | M2 | contradictory | 107 | 12% | 0% | 88% | 83% | 16% | 1% |
| dev-shared 24.12 | M2 | cooperative | 107 | 3% | 0% | 97% | 85% | 12% | 3% |
| dev-shared 24.12 | M2 | vague | 107 | 24% | 34% | 42% | 73% | 20% | 7% |
| T-322 до | M2 | contradictory | 107 | 11% | 0% | 89% | 81% | 15% | 4% |
| T-322 до | M2 | cooperative | 107 | 11% | 0% | 89% | 87% | 9% | 3% |
| T-322 до | M2 | vague | 107 | 21% | 20% | 60% | 75% | 19% | 6% |
| T-322 после | M2 | contradictory | 107 | 1% | 0% | 99% | 91% | 8% | 2% |
| T-322 после | M2 | cooperative | 107 | 0% | 0% | 100% | 84% | 13% | 3% |
| T-322 после | M2 | vague | 107 | 16% | 13% | 71% | 66% | 30% | 4% |
| T-321 после | M2 | contradictory | 107 | 4% | 0% | 96% | 78% | 19% | 3% |
| T-321 после | M2 | cooperative | 107 | 0% | 0% | 100% | 93% | 6% | 2% |
| T-321 после | M2 | vague | 107 | 17% | 23% | 60% | 81% | 17% | 2% |

| Характер | Как рассказано | Требований | Записано полностью | частично | нет |
|---|---|---|---|---|---|
| contradictory | сразу полностью | 462 | 82% | 14% | 3% |
| cooperative | сразу полностью | 482 | 86% | 11% | 3% |
| vague | сначала в общих словах | 284 | 70% | 25% | 5% |
| vague | сразу полностью | 16 | 56% | 25% | 19% |

```
uv run python -m reqgraph_evals.vague --out evals/reports/vague-losses-2026-12-31.md \
  --run "dev-shared 24.12=evals/reports/dialogs/results-2026-12-24-polza-dev-shared=evals/reports/labels/pairs-results-2026-12-24-polza-dev-shared.csv" \
  --run "T-322 до=evals/reports/dialogs/results-2026-12-29-polza-t322-before=evals/reports/labels/pairs-results-2026-12-29-polza-t322-before.csv" \
  --run "T-322 после=evals/reports/dialogs/results-2026-12-29-polza-t322-after=evals/reports/labels/pairs-results-2026-12-29-polza-t322-after.csv" \
  --run "T-321 после=evals/reports/dialogs/results-2026-12-29-polza-t321-after=evals/reports/labels/pairs-results-2026-12-29-polza-t321-after.csv"
```
