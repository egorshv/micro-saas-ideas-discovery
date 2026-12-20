# Источники проектных принципов

Дата просмотра перечисленных материалов: **2026-12-20**.
Ссылки на `main` описывают просмотренную редакцию и могут измениться.
Это атрибуция принципов, а не утверждение об эффективности чужих навыков.
В репозиторий не включён скопированный код или большие текстовые фрагменты
перечисленных проектов; инструкции, схемы, валидатор и тесты написаны для этой задачи.

| Источник | Что использовано как ориентир | Что не перенесено |
|---|---|---|
| [Agent Skills specification](https://agentskills.io/specification) | `SKILL.md`, frontmatter, относительные ссылки, разделение основной инструкции и справочников | Привязка к одному клиенту |
| [Anthropic skill-creator](https://github.com/anthropics/skills/blob/main/skills/skill-creator/SKILL.md) | Цикл разработки, тестовые запросы, сравнение с baseline, честный учёт непройденных проверок | Зависимость от конкретного тестового раннера/агентов |
| [obra/superpowers — brainstorming](https://github.com/obra/superpowers/blob/main/skills/brainstorming/SKILL.md) | Разделение согласованной спецификации и реализации | Обязательное повторное интервью при уже известных ответах |
| [highstat/product-opportunity](https://github.com/highstat/product-opportunity/blob/main/SKILL.md) | Ограничения основателя, исследование проблем, отбор, критический проход, проверочный эксперимент | Только inbound; вывод, что наличие платного конкурента само по себе доказывает спрос |
| [ANVEAI/idea-hunt-skill](https://github.com/ANVEAI/idea-hunt-skill/blob/main/SKILL.md) | Поиск повторяющейся боли и существующих затрат; тест оплаты | Обязательный AI-native продукт, неподтверждённая статистика, приравнивание задания с бюджетом к покупке |
| [valtterimelkko/agent-workflow-skills — saas-idea-finder](https://github.com/valtterimelkko/agent-workflow-skills/blob/main/skills/saas-idea-finder/SKILL.md) | Разнообразие источников, устранение повторов | Обязательные платные коннекторы, приравнивание популярного тренда к спросу |
| [kirillpolevoy/claude-saas-eval-skills](https://github.com/kirillpolevoy/claude-saas-eval-skills) | Доступность покупателей как условие; первичный фильтр перед баллами | Цели в миллионах ARR как рамка для месячного MVP |
| [gabrieldejesusrodrigues — startup-idea-validator](https://github.com/gabrieldejesusrodrigues/agent-skills/blob/main/skills/startup-idea-validator/SKILL.md) | Проверка с разных позиций и дедупликация | Согласие нескольких агентов как независимое рыночное доказательство |

## Инфраструктурная документация

Workflow ссылается на `actions/checkout@v7` и `actions/setup-python@v7`.
Синтаксис проверен по официальным README:
[checkout](https://github.com/actions/checkout) и
[setup-python](https://github.com/actions/setup-python).
Workflow подготовлен, но в удалённом GitHub Actions при создании архива не запускался.
Это отдельные инструменты CI; исходники действий не включены в этот репозиторий.

## О границах выводов

Сравнение публичных инструкций — не экспериментальное подтверждение, что какой-либо
из перечисленных скиллов приводит к успешному запуску SaaS. Числа отбора, бюджет
месячного MVP и веса оценок этого проекта — явно заданные эвристики под задачу
пользователя, а не опубликованные отраслевые закономерности.
