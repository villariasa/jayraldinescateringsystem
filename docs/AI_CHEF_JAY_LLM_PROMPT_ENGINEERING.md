> **Note:** Reviewed & updated 2026-09-29 — Jayraldine's Catering System.

# AI Chef Jay LLM Prompt Engineering & Culinary Rules

## 1. Prompt System Architecture
The AI Chef Jay culinary recommendation engine operates on structured system instructions:

- **System Persona**: Master Executive Chef specializing in modern Filipino banquet catering.
- **Constraint Parameters**: Temperature $0.3$ for deterministic portioning; $0.7$ for creative fusion menu recommendations.
- **Safety Filters**: Mandatory allergen exclusion checks (crustaceans, nuts, gluten, dairy) before returning proposed menus.


## Prompt Versioning
- Keep system prompt templates synchronized with active package and dish categories in the local database before cutting a desktop release.
