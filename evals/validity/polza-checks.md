# Профиль `polza`: проверки до dev-прогона (24.12.2026)

Профиль `polza` (`llm/roles.yaml`) — те же три модели, что в `cheap`, через Polza.ai: агенты
`deepseek/deepseek-v4-flash` (запас — Gemini Flash-Lite, как в cheap), симулятор и судья
`qwen/qwen3.8-27b` без рассуждений, эмбеддинги `google/gemini-embedding-001`. `cheap` не тронут: это
OpenRouter, резерв. Провайдер пишется в `models` каждого прогона (`polza/…`).

- **Ключ:** переменная `POLZA_API_KEY`. В облаке ключ подставляет прокси (сетевой секрет на хосте
  polza.ai), переменная может отсутствовать — роутер тогда шлёт заглушку. Локально — в `.env`.
- **Цены** — в рублях (polza.ai, 24.12), в доллары по `rub_per_usd: 80`. Курс занижен нарочно:
  долларов выходит больше, лимиты `--max-usd` и бюджет прогона срабатывают раньше. В финальной матрице S6
  курс ЦБ на дату `matrix --final` берёт сам (T-602, 29.12).
- **Не проверено вызовом:** формат отключения рассуждений Qwen (`reasoning: {enabled: false}` как у
  OpenRouter), закрепление провайдера модели у Polza. Поэтому — проверки ниже.

## Порядок проверок (каждая — после согласия автора на платные вызовы)

| # | Что | Команда | Правило | Цена |
|---|---|---|---|---|
| 1 | Рассуждения Qwen выключены | один вызов судьи: `uv run python -m reqgraph_evals.judgeprobe --model polza/qwen/qwen3.8-27b --reasoning off --out evals/reports/judgeprobe-<дата>-polza-off.json` и посмотреть выходные токены на вызов | без рассуждений ~100–200 выходных токенов на вызов, с ними ~1600 (journal T-310); если много — сменить параметр (`reasoning_effort`) и повторить | < 1 ₽ (43 вызова судьи) |
| 2 | Судья не хуже | тот же файл из п. 1: каппа «полностью или нет» на 43 эталонах автора | правило T-310: κ ≥ 0,8 | входит в п. 1 |
| 3 | Симулятор не хуже | `uv run python -m reqgraph_evals.simprobe --models polza/qwen/qwen3.8-27b --reasoning off --out evals/reports/simprobe-<дата>-polza-off.json` | правило T-310: названо ≥ 38 из 46, лишних не больше, чем в полном режиме, + 2 | ~1 ₽ (20 вызовов) |
| 4 | Эмбеддинги те же | вектор одного текста через `polza` и напрямую через Gemini (профиль `free`), косинус | косинус ≥ 0,999 и 3072 числа (как 10.11); иначе — решение автора | < 0,1 ₽ |
| 5 | Агенты отвечают | `uv run reqgraph-evals matrix --profile polza --scenarios dev-01 --characters cooperative --methods M1 --max-usd 0.3 --tag polza-smoke` | прогон без ошибки, в `models` — `polza/…`, `fallback_calls` = 0 | ~10 ₽ (один прогон) |

Всего — около 15 ₽ (меньше $0,2). Затем — общий dev-прогон (`dev-run-plan.md`) с `--profile polza`.

Если п. 1–4 не проходят, dev-прогон не запускается: это решение автора (другой параметр, другой
провайдер или ждать OpenRouter).

Вектор для п. 4:

```
uv run python -c "import asyncio, math; from reqgraph.llm.embed import embed; t=['Система должна отправлять напоминание за сутки.']; a=asyncio.run(embed(t, profile='polza'))[0]; b=asyncio.run(embed(t, profile='free'))[0]; print(len(a), sum(x*y for x,y in zip(a,b))/math.sqrt(sum(x*x for x in a)*sum(y*y for y in b)))"
```
