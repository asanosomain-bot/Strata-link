# Security

Strata Link is designed to be reached **only over Tailscale** (or your home LAN).

- Never port-forward it, and never put it behind a public tunnel.
- The pairing code gates first access; afterwards a long random token is used.
- Strata's own API key is read locally on the PC and is never sent to the phone.
- `strata-link-config.json` contains the access token. Never commit or share it.
  Delete it and restart to rotate both the pairing code and the token.
- Anyone who can reach the PC over your tailnet and knows the pairing code can
  chat with your model and load/unload it. Treat the code like a password.
