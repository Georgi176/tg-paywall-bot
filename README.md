# 🔐 tg-paywall-bot — Платные подписки в закрытый Telegram-канал и биллинг

[![Paywall & Billing CI](https://github.com/Georgi176/tg-paywall-bot/actions/workflows/ci.yml/badge.svg)](https://github.com/Georgi176/tg-paywall-bot/actions/workflows/ci.yml)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)
![HMAC-SHA256](https://img.shields.io/badge/security-HMAC--SHA256-success)
![Docker Ready](https://img.shields.io/badge/deploy-Docker-2496ED)

Автоматизированная система **платного доступа (Paywall) для закрытых Telegram-каналов, VIP-клубов и образовательных сообществ**. Включает генерацию счетов, криптографически защищённый приём платёжных вебхуков (`HMAC-SHA256`), защиту от повторного начисления (идемпотентность), реферальную программу и автоматический контроль истечения подписки.

---

## ✨ Возможности

- **Тарифные планы**: гибкая настройка подписок (30 / 90 / 365 дней) с суммированием дней при досрочном продлении.
- **Безопасный Webhook-сервер (`POST /webhook/payment`)**: проверка подписи `X-Webhook-Signature` по алгоритму `HMAC-SHA256` (`hmac.compare_digest`) и идемпотентная обработка `event_id`.
- **Управление доступом к каналу**: генерация одноразовых invite-ссылок (`member_limit=1`) и автоматическое исключение пользователей с истёкшей подпиской.
- **Реферальная программа (`/ref`)**: персональные deep-link ссылки (`?start=ref_<id>`) с автоначислением бонусных дней пригласившему после первой оплаты друга.
- **Финансовая аналитика (`/revenue`)**: сводка активных подписчиков и общей выручки для владельца канала.

---

## 🏗 Схема биллинга

```mermaid
flowchart LR
    U["Подписчик"] -->|"Выбирает тариф"| R["PaywallBotRouter"]
    R -->|"Создаёт Invoice"| DB[("PaywallDatabase")]
    PG["Платёжный шлюз"] -->|"POST /webhook/payment + HMAC"| WH["Webhook Server"]
    WH -->|"Проверка подписи + идемпотентность"| DB
    DB -->|"Активация + бонус рефереру"| TG["Одноразовая ссылка в VIP-канал"]
```

---

## 🚀 Быстрый запуск

```bash
# Полная демонстрация оплаты, HMAC-вебхука и реферального бонуса
python3 main.py --db :memory: --demo

# Боевой запуск (бот + HTTP сервер вебхуков на порту 8080)
export BOT_TOKEN="ваш_токен"
export CHANNEL_ID="-1001234567890"
export WEBHOOK_SECRET="секретный_ключ_шлюза"
python3 main.py --seed
```

### Запуск в Docker

```bash
cp .env.example .env
docker compose up -d --build
```

---

## 🧪 Тестирование

```bash
python3 -m unittest discover -s tests -v
```

## 📄 Лицензия

MIT
