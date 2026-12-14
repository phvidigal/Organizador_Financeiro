"""Categorização de transações: palpite da Pluggy, regras do titular, correção manual.

Até dez/2026 a categoria vinha de um LLM local (Ollama); foi removido. Hoje a
categoria é a que a Pluggy atribuiu, traduzida pelo de/para de
`app/services/pluggy/category_map.py`, com as regras do titular por cima.

| Módulo | Muda quando | Conhece |
|---|---|---|
| `catalog.py` | a taxonomia muda | SQLAlchemy (só leitura) |
| `decide.py` | a regra de NEEDS_REVIEW muda | **nada (puro)** + o de/para |
| `rules.py` | as regras do titular mudam | SQLAlchemy |
| `store.py` | as colunas de categorização mudam | SQLAlchemy |
| `job.py` | a orquestração muda | todos acima |
| `runner.py` | — | é a única parte que fala com o event loop |
"""
