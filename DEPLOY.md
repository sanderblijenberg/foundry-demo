# How I deployed it (self-hosted, December 2026)

A short account of how the demo runs at home. The design and the security choices are in the [README](README.md). This page is only about getting it running.

## What runs where

| Part | Where | Version |
|---|---|---|
| Dify (agent platform, the flows) | App on a home TrueNAS server, reached over HTTPS on a local hostname | 1.21.0 |
| Ollama (models) | Windows PC with an AMD RX 7900 XTX | 0.40.22 |
| Warehouse API and MCP server | Same PC, one process on port 8000 | this repo |

Models: `nimble` (Jev-style decision model, routing), `qwen3.5:9b` (parameter extraction and the answer), `qwen3.6:27b` (the agent app and the plain flow). Nothing leaves the house.

## Steps

1. **Models.** Install Ollama on the PC and pull the three models (`ollama pull nimble`, `qwen3.5:9b`, `qwen3.6:27b`). Let Ollama listen on the LAN so Dify can reach it. That port is then open to the whole network (see Limits in the README).
2. **Backend.** Create the virtual environment as in the README, then start `run-backend.ps1`. It serves the warehouse API and the MCP server on port 8000 and refuses to start unless `MCP_API_KEY` and `MCP_ALLOWED_CLIENTS` are set. Here the key is `none` and only the Dify host is allowed. I run it as a Windows scheduled task so it comes back after a reboot, with a firewall rule that only lets the Dify host in.
3. **Dify.** Install Dify as an app on the server. In Dify, install the Ollama model plugin and add the three models with base URL `http://<pc>:11434`. Add the MCP server as a tool provider (`http://<pc>:8000/mcp`). Allow that one private address in Dify's SSRF proxy, otherwise Dify blocks calls to the LAN.
4. **Apps.** Import the files in `dify/` with *Create from DSL file*. Point every tool node at your own MCP provider and every model node at your own Ollama models. In the Jev flow, set the HTTP node to `http://<pc>:11434/v1/systemone`. Publish.
5. **Approver.** Approvals are given outside Dify with `approve.ps1` (or `python tools/approve.py`), using the approver key that neither Dify nor the MCP server has.
6. **Before a demo.** Run `.\demo-check.ps1`. It resets the warehouse, keeps the models loaded for three hours and checks the backend, the models and Dify.

## Lessons from doing it

- **Check every path after importing or copying an app.** A copied app came back with two tool parameters silently emptied (the release reason and the approval id). The flow still published. Only a run down the release path showed it.
- **Keep the decision model warm through its own endpoint.** A call to `/api/generate` does not load `nimble`. `demo-check.ps1` warms it with a request to `/v1/systemone` and a `keep_alive`.
- **Build the request to the decision model in code.** The user's text goes in with `json.dumps`, so it can never change the model or the questions.
- **Restart the backend carefully.** After stopping the scheduled task, wait until it has really stopped before starting it again, or the restart is silently skipped. `demo-check.ps1` does this.
- **A Dify export is a zip** with the app as `app.yaml` inside. The files in `dify/` are that YAML, without secrets.

## Moving it to Azure

The MCP server and the warehouse rule move to Microsoft Foundry unchanged. The flow is rebuilt there. See *Deploy to Microsoft Foundry* in the README. That path is described, not yet tested.
