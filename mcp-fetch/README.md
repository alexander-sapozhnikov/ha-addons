# MCP Fetch

Local Fetch MCP server for Home Assistant's **Model Context Protocol Client**
integration. It downloads an HTTP/HTTPS page and returns its content as
Markdown.

The add-on listens on port **8905** on the Home Assistant host and exposes the
Streamable HTTP endpoint at:

```
http://<HA-IP>:8905/mcp
```

There is no authentication; the port is intended for the local network only.
Do not forward it to the internet.

The Fetch MCP server runs with its default SSRF guard: private, loopback,
link-local and metadata addresses are refused. JavaScript is not executed; use
a browser-based MCP server for JavaScript-only pages.

## Connect to Home Assistant

1. Start the add-on.
2. Go to **Settings → Devices & services → Add integration**.
3. Select **Model Context Protocol Client**.
4. Enter `http://<HA-IP>:8905/mcp`.
5. Open the DeepSeek Conversation agent settings and enable the new MCP tool
   set under **AI tools**.

The add-on's port can be changed in its network settings if 8905 is occupied.
