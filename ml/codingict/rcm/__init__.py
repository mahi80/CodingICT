"""US revenue cycle: build a complete 837P, send it through a clearinghouse adapter, read 999 / 277CA / 835 back, and
work denials (corrected claims, appeal packets, write-offs). Synthetic data only until a clearinghouse sandbox and a
licensed validator are connected; the in-house validator checks structure and required fields, not payer rules."""
