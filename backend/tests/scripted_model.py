"""A stand-in for the AI model, so the real coding agents can be tested without an account.

It speaks the Anthropic, Gemini and OpenAI (Responses and Chat Completions) APIs, calls the given tools one after another and then answers with a fixed text.
Everything the agent sends is kept in `requests`, which shows what the model would have known.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import threading


def flat(tools: list[dict], space: str | None = None) -> list[dict]:
    found = []
    for tool in tools:
        if tool.get("type") == "namespace":
            found += flat(tool.get("tools") or [], tool["name"])
        elif tool.get("name"):
            found.append({"name": tool["name"], "namespace": space})
    return found


class ScriptedModel:
    def __init__(self, calls: list[tuple[str, dict]], answer: str):
        self.calls, self.answer, self.requests = calls, answer, []
        model = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if "count_tokens" in self.path or "countTokens" in self.path:
                    return self.reply(json.dumps({"input_tokens": 10, "totalTokens": 10}), "application/json")
                if "contents" in body:
                    return self.gemini(body)
                if self.path.endswith("/chat/completions"):
                    return self.chat(body)
                if "messages" in body:
                    return self.anthropic(body)
                if "input" in body:
                    return self.openai(body)
                return self.reply("{}", "application/json")

            def do_GET(self) -> None:
                self.reply("{}", "application/json")

            do_HEAD = do_GET

            def reply(self, text: str, kind: str) -> None:
                data = text.encode()
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)

            def anthropic(self, body: dict) -> None:
                offered = [t["name"] for t in body.get("tools") or []]
                parts = [p for m in body["messages"] if isinstance(m["content"], list) for p in m["content"]]
                looked = {p["id"] for p in parts if p.get("type") == "tool_use" and p["name"] == "ToolSearch"}
                done = sum(p.get("type") == "tool_result" and p["tool_use_id"] not in looked for p in parts)
                call = model.next(offered, done, body)
                if call is None and done < len(model.calls) and "ToolSearch" in offered and not looked:
                    # Claude Code names the tools of MCP servers and loads them when the model asks for them.
                    names = {n for name, _ in model.calls for n in re.findall(rf"mcp__\w+__{name}\b", json.dumps(body))}
                    call = ("ToolSearch", {"query": f"select:{','.join(sorted(names))}", "max_results": 20}) if names else None
                if call:
                    block = {"type": "tool_use", "id": f"toolu_{len(model.requests)}", "name": call[0], "input": {}}
                    delta = {"type": "input_json_delta", "partial_json": json.dumps(call[1])}
                else:
                    block, delta = {"type": "text", "text": ""}, {"type": "text_delta", "text": model.answer}
                usage = {"input_tokens": 10, "output_tokens": 10}
                message = {"id": f"msg_{len(model.requests)}", "type": "message", "role": "assistant", "model": body.get("model"),
                           "content": [], "stop_reason": None, "stop_sequence": None, "usage": usage}
                stop = "tool_use" if call else "end_turn"
                if not body.get("stream"):
                    full = {**block, "input": call[1]} if call else {**block, "text": model.answer}
                    return self.reply(json.dumps({**message, "content": [full], "stop_reason": stop}), "application/json")
                events = [
                    {"type": "message_start", "message": message},
                    {"type": "content_block_start", "index": 0, "content_block": block},
                    {"type": "content_block_delta", "index": 0, "delta": delta},
                    {"type": "content_block_stop", "index": 0},
                    {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": usage},
                    {"type": "message_stop"},
                ]
                self.reply("".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events), "text/event-stream")

            def openai(self, body: dict) -> None:
                # Codex groups the tools of an MCP server: {"type": "namespace", "name": "mcp__server", "tools": [...]}
                spaces = {t["name"]: t.get("namespace") for t in flat(body.get("tools") or [])}
                items = body["input"] if isinstance(body["input"], list) else []
                done = sum(i.get("type") == "function_call_output" for i in items)
                call = model.next(list(spaces), done, body)
                number = len(model.requests)
                if call:
                    item = {"type": "function_call", "id": f"fc_{number}", "call_id": f"call_{number}", "name": call[0],
                            "arguments": json.dumps(call[1]), "status": "completed"}
                    if spaces[call[0]]:
                        item["namespace"] = spaces[call[0]]
                else:
                    item = {"type": "message", "id": f"msg_{number}", "role": "assistant", "status": "completed",
                            "content": [{"type": "output_text", "text": model.answer, "annotations": []}]}
                whole = {"id": f"resp_{number}", "object": "response", "status": "completed", "output": [item],
                         "usage": {"input_tokens": 10, "output_tokens": 10, "total_tokens": 20}}
                events = [
                    {"type": "response.created", "response": {**whole, "status": "in_progress", "output": []}},
                    {"type": "response.output_item.done", "output_index": 0, "item": item},
                    {"type": "response.completed", "response": whole},
                ]
                self.reply("".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events), "text/event-stream")

            def chat(self, body: dict) -> None:
                offered = [t["function"]["name"] for t in body.get("tools") or []]
                call = model.next(offered, sum(m["role"] == "tool" for m in body["messages"]), body)
                if call:
                    tool = {"index": 0, "id": f"call_{len(model.requests)}", "type": "function",
                            "function": {"name": call[0], "arguments": json.dumps(call[1])}}
                    said = {"role": "assistant", "content": None, "tool_calls": [tool]}
                else:
                    said = {"role": "assistant", "content": model.answer}
                whole = {"id": f"chat_{len(model.requests)}", "created": 0, "model": body.get("model")}
                stop = "tool_calls" if call else "stop"
                if not body.get("stream"):
                    choice = {"index": 0, "message": said, "finish_reason": stop}
                    return self.reply(json.dumps({**whole, "object": "chat.completion", "choices": [choice]}), "application/json")
                usage = {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20}
                chunks = [
                    {**whole, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": said, "finish_reason": None}]},
                    {**whole, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": {}, "finish_reason": stop}],
                     "usage": usage},
                ]
                self.reply("".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n", "text/event-stream")

            def gemini(self, body: dict) -> None:
                offered = [f["name"] for t in body.get("tools") or [] for f in t.get("functionDeclarations", [])]
                done = sum("functionResponse" in part for c in body["contents"] for part in c.get("parts", []))
                call = model.next(offered, done, body)
                if (body.get("generationConfig") or {}).get("responseMimeType") == "application/json":
                    part = {"text": json.dumps({"next_speaker": "user", "reasoning": "It is finished."})}
                else:
                    part = {"functionCall": {"name": call[0], "args": call[1]}} if call else {"text": model.answer}
                answer = {"candidates": [{"index": 0, "finishReason": "STOP", "content": {"role": "model", "parts": [part]}}],
                          "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 10, "totalTokenCount": 20}}
                if "stream" in self.path:
                    return self.reply(f"data: {json.dumps(answer)}\n\n", "text/event-stream")
                self.reply(json.dumps(answer), "application/json")

            def log_message(self, *args) -> None:
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}"

    def next(self, offered: list[str], done: int, body: dict) -> tuple[str, dict] | None:
        """The next call, under the name this agent gives the tool. Side requests without our tools get the answer."""
        self.requests.append({"offered": offered, "text": json.dumps(body, ensure_ascii=False)})
        if done >= len(self.calls):
            # Without a person, Cline goes on until this tool is called.
            return ("submit_and_exit", {"summary": self.answer, "verified": True}) if "submit_and_exit" in offered else None
        name, arguments = self.calls[done]
        full = next((o for o in offered if o.endswith(name)), None)
        if full is None and "call_mcp_tool" in offered:  # Antigravity has one tool for all MCP servers
            return "call_mcp_tool", {"ServerName": "decisioncontext", "ToolName": name, "Arguments": arguments}
        return (full, arguments) if full else None

    def __enter__(self) -> ScriptedModel:
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *args) -> None:
        self.http.shutdown()
        self.http.server_close()
