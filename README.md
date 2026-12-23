# MCP-MagicQ

Управление световым софтом ChamSys MagicQ PC через Claude: группы, палитры с веером, запись и проверка кьюх, шоу под трек.

> **Некоммерческий проект.** Сделан не разработчиками ChamSys и не является их продуктом. Это только интеграция с их световым софтом, бесплатно для всех. ChamSys Ltd проект не поддерживает. MagicQ и ChamSys - товарные знаки их владельцев.

> **Non-commercial, unofficial project.** Not made by the ChamSys developers and not a ChamSys product, only an integration with their lighting software. Free for everyone. Not supported by ChamSys Ltd. MagicQ and ChamSys are trademarks of their respective owners.

## Что нужно
Windows, MagicQ PC (проверено на 1.9.9), Python 3.12, Claude Code.

## Установка
По шагам в файле [УСТАНОВКА.md](УСТАНОВКА.md).

## Что внутри
- `server.py`, `magicq_mcp/` - MCP-сервер, 34 инструмента
- `skill/` - скилл для Claude: как работать с пультом
- `notes/` - анкета по площадке, рецепты эффектов, шоу под трек
- `show/show_template.py` - пустой шаблон шоу

## Важно
- Сохраните шоу перед первой записью и сначала попробуйте дома, не на площадке.
- Файлы шоу сервер не читает и не меняет. Команды сохранения, загрузки и выключения заблокированы.
- Запись кьюх меняет шоу и требует подтверждения.
- Номера групп и палитр берутся из вашего шоу, в коде ничьей площадки нет.

## Дополнительно, по желанию
- Голос: `Start-Voice.bat`, нужен `requirements.txt`. Слова для своей площадки: `data/voice_aliases.json` по образцу `data/voice_aliases.example.json`.
- Настройки: `data/config.json` (адрес, порты, `speed_taps` для темпа).
- Руководство MagicQ для поиска: положите его как `data/manual.pdf`.
- Уведомления в Telegram: `data/notify.env` с `TELEGRAM_BOT_TOKEN` и `TELEGRAM_ADMIN_USER_ID`. Никому не отправляйте этот файл.
