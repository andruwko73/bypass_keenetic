
# Проверка доступности HTML и завершения обновления

- При пустом кэше, отсутствии выбранного протокола и недоступном Telegram реальные заглушки и панели HTML не должны обращаться к сети; проверки остаются в фоновых процессах.
- Реальные вложенные shell-функции запуска проверяются с постоянно неготовой программой: не более двух попыток, затем терминальная ошибка и штатное восстановление. Счётчики вложенных циклов независимы.
- Для закреплённой версии браузерного инструмента закреплять поддерживаемую ОС CI; обновление ubuntu-latest не должно ломать установку браузера.

## Proxy state recovery

- Для обновлений проверять boot/PID/start ticks, передачу worker → shell, исчезнувший процесс, PID reuse и продолжающийся detached updater. Медленный живой процесс и неизвестное состояние `/proc` не объявлять завершёнными по таймеру. Основной бот не является владельцем фоновой команды.
- Начальный snapshot должен показывать реальное продвижение и завершаться до замены файлов в пределах бюджета. Проверять большие данные, ссылки в пути `/opt`, разные файловые системы, неполный снимок и сохранение исходных данных. Стендовые тесты не называть физической USB-приёмкой.

- Client refresh must distinguish bot readiness from polling. Test healthy API with polling false or missing; do not let JavaScript replace the server's cautious status with a false working-bot claim.

- After a successful hot apply, verify subsequent controlled-load confirmation uses the committed logical config. Test stale/missing/corrupt receipts, PID reuse, API/I/O failure, pending transactions, manual supersession and bounded rollback. Never adopt unknown runtime from tags alone or require Telegram reachability for manual intent. Recovery must not run from GET or automatic failure fallback.

- Check call signalling with real DNS answers retained through a full repair, a mangle reset and a repeat without another lookup. Verify owner changes separately. Never flush mixed signal sets or let a refreshed clock hide a changed route.
