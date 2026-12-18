# Vendor and subprocessor management policy (DRAFT 0.1)

Before a vendor processes customer or patient data, the security lead:
- checks its security evidence (SOC 2 report or ISO 27001 certificate);
- signs a BAA (HIPAA) or DPA where personal data is involved;
- records the vendor below.

Each vendor is reviewed yearly.

| Vendor | Use | Data it sees | BAA / DPA | Status |
|---|---|---|---|---|
| Render | Hosting of the API, web and disk | All application data | **None** | Demo only: synthetic data. Confirm whether a BAA-eligible plan exists before PHI |
| OpenRouter (and the model provider behind it) | LLM second opinion, AI planner | Note text sent for review (planner: codes only) | **None** | Synthetic data only. Use a BAA-covered LLM provider or self-hosted Ollama for PHI |
| Google, Microsoft | Sign-in | Name, email | Provider terms | In use |
| GitHub | Code, CI | Source code; no customer data (secret scan in CI) | Provider terms | In use |
| SMTP provider / webhook target (alerts) | Alerts | Alert titles, ids and counts; no PHI by design | Not chosen | Not configured |
| Clearinghouse (future) | US claims | Claim data (PHI) | BAA required | Not chosen |

**Gap:** no BAAs signed; no vendor reviews done.
