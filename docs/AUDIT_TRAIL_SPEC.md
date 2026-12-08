> **Note:** Reviewed & updated 2026-09-29 — Jayraldine's Catering System.

# Audit Trail Specification

## Logged Actions
- User Authentication (Login, Logout, Failed Attempts)
- Financial Updates (Invoice creation, Payment recording)
- Booking Alterations & Cancellations
- Customer Merges & Deletions


## Actor Attribution
- Every financial and booking mutation records the authenticated user ID, timestamp, and source device identifier.
