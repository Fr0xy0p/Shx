"""Unified multi-provider LLM client supporting Gemini, OpenAI, Groq, and Ollama."""

import json
import re
from typing import Dict, Any, Generator, Optional, List
from pydantic import BaseModel, Field

from shx.core.config import ShxConfig, load_config, SUPPORTED_PROVIDERS
from shx.llm.prompts import (
    build_translation_prompt,
    build_fix_prompt,
    build_commit_prompt,
    build_conflict_prompt,
    SYSTEM_EXPLAINER_PROMPT,
)


def strip_reasoning_blocks(text: str) -> str:
    """Strip internal reasoning tags (<think>...</think>) from LLM outputs."""
    return re.sub(r"(?is)<think>.*?</think>", "", text).strip()


class FlagExplanation(BaseModel):
    flag: str
    description: str


class CommandSuggestion(BaseModel):
    command: str
    summary: str
    flags_breakdown: List[FlagExplanation] = Field(default_factory=list)
    notes: Optional[str] = ""
    raw_response: Optional[str] = None


class CommitMessage(BaseModel):
    """Structured Conventional Commit message."""

    title: str
    body: List[str] = Field(default_factory=list)

    def full_message(self) -> str:
        """Format full commit message string for git commit."""
        clean_title = self.title.strip()
        if self.body:
            bullets = "\n".join(f"- {b.strip().lstrip('- ')}" for b in self.body if b.strip())
            if bullets:
                return f"{clean_title}\n\n{bullets}"
        return clean_title


class ConflictResolution(BaseModel):
    """Analysis and proposed clean code for a git merge conflict."""

    explanation_ours: str
    explanation_theirs: str
    resolution_code: str
    reasoning: str


class LLMError(Exception):
    """Custom exception for LLM provider errors."""
    pass


class LLMClient:
    """Dispatches requests to Gemini, OpenAI, Groq, or Ollama."""

    def __init__(self, config: Optional[ShxConfig] = None):
        self.config = config or load_config()

    def translate(self, query: str, context: Dict[str, Any], max_tokens: int = 250) -> CommandSuggestion:
        """Translate natural language query into verified shell command JSON."""
        sys_prompt, user_msg = build_translation_prompt(query, context)
        provider = self.config.default_provider.lower()

        raw_text = self._generate_completion(provider, sys_prompt, user_msg, max_tokens=max_tokens)
        cleaned_text = strip_reasoning_blocks(raw_text)
        return self._parse_suggestion_json(cleaned_text)

    def fix(
        self,
        failed_command: str,
        error_output: str = "",
        exit_code: Optional[int] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> CommandSuggestion:
        """Diagnose a failed command and error output, returning a verified fix command suggestion."""
        from shx.core.context import get_system_context

        ctx = context or get_system_context()
        sys_prompt, user_msg = build_fix_prompt(failed_command, error_output, exit_code, ctx)
        provider = self.config.default_provider.lower()

        raw_text = self._generate_completion(provider, sys_prompt, user_msg, max_tokens=250)
        cleaned_text = strip_reasoning_blocks(raw_text)
        return self._parse_suggestion_json(cleaned_text)

    def explain(self, command_or_output: str, is_error: bool = False) -> str:
        """Generate deep explanation of cryptic command flags or command output."""
        provider = self.config.default_provider.lower()
        if is_error:
            user_msg = f"Please explain this terminal error output and provide a solution:\n```\n{command_or_output}\n```"
        else:
            user_msg = f"Please explain this shell command in detail:\n```bash\n{command_or_output}\n```"

        raw_text = self._generate_completion(provider, SYSTEM_EXPLAINER_PROMPT, user_msg, max_tokens=500)
        return strip_reasoning_blocks(raw_text)

    def generate_commit_message(
        self,
        staged_diff: str,
        staged_stat: str = "",
        recent_commits: Optional[List[str]] = None,
        branch_name: str = "",
        max_tokens: int = 350,
    ) -> CommitMessage:
        """Synthesize a Conventional Commit message from staged git changes."""
        sys_prompt, user_msg = build_commit_prompt(staged_diff, staged_stat, recent_commits, branch_name)
        provider = self.config.default_provider.lower()

        raw_text = self._generate_completion(provider, sys_prompt, user_msg, max_tokens=max_tokens)
        cleaned_text = strip_reasoning_blocks(raw_text)
        return self._parse_commit_json(cleaned_text)

    def resolve_conflict(
        self,
        file_path: str,
        ours_label: str,
        ours_code: str,
        theirs_label: str,
        theirs_code: str,
        base_code: Optional[str] = None,
        context_before: str = "",
        context_after: str = "",
        max_tokens: int = 600,
    ) -> ConflictResolution:
        """Analyze merge conflict and return explanations plus clean resolved code."""
        sys_prompt, user_msg = build_conflict_prompt(
            file_path=file_path,
            ours_label=ours_label,
            ours_code=ours_code,
            theirs_label=theirs_label,
            theirs_code=theirs_code,
            base_code=base_code,
            context_before=context_before,
            context_after=context_after,
        )
        provider = self.config.default_provider.lower()

        raw_text = self._generate_completion(provider, sys_prompt, user_msg, max_tokens=max_tokens)
        cleaned_text = strip_reasoning_blocks(raw_text)
        return self._parse_conflict_json(cleaned_text)

    def stream_explanation(self, command_or_output: str, is_error: bool = False) -> Generator[str, None, None]:
        """Stream explanation chunks."""
        provider = self.config.default_provider.lower()
        if is_error:
            user_msg = f"Please explain this terminal error output and provide a solution:\n```\n{command_or_output}\n```"
        else:
            user_msg = f"Please explain this shell command in detail:\n```bash\n{command_or_output}\n```"

        yield from self._stream_completion(provider, SYSTEM_EXPLAINER_PROMPT, user_msg, max_tokens=500)

    def _generate_completion(
        self,
        provider: str,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 250,
    ) -> str:
        """Direct completion generation dispatch."""
        if provider == "gemini":
            return self._call_gemini(system_prompt, user_prompt, max_tokens=max_tokens)
        elif provider in ("openai", "groq", "ollama"):
            return self._call_openai_compatible(provider, system_prompt, user_prompt, max_tokens=max_tokens)
        else:
            supported = ", ".join(SUPPORTED_PROVIDERS)
            raise LLMError(f"Unsupported provider: '{provider}'. Supported: {supported}.")

    def _stream_completion(
        self,
        provider: str,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 500,
    ) -> Generator[str, None, None]:
        """Streaming completion dispatch."""
        if provider == "gemini":
            yield from self._stream_gemini(system_prompt, user_prompt)
        elif provider in ("openai", "groq", "ollama"):
            yield from self._stream_openai_compatible(provider, system_prompt, user_prompt, max_tokens=max_tokens)
        else:
            supported = ", ".join(SUPPORTED_PROVIDERS)
            raise LLMError(f"Unsupported provider: '{provider}'. Supported: {supported}.")

    # ---- Google Gemini Provider ----
    def _call_gemini(self, system_prompt: str, user_prompt: str, max_tokens: int = 250) -> str:
        api_key = self.config.get_api_key("gemini")
        if not api_key:
            raise LLMError(
                "Gemini API key not found.\n"
                "Set it via `export GEMINI_API_KEY='your-key'` or configure using `shx config`."
            )
        try:
            from google import genai
            client = genai.Client(api_key=api_key)
            model_name = self.config.get_model("gemini")
            config = {"system_instruction": system_prompt}
            if max_tokens:
                config["max_output_tokens"] = max_tokens
            response = client.models.generate_content(
                model=model_name,
                contents=user_prompt,
                config=config,
            )
            return response.text or ""
        except LLMError:
            raise
        except Exception as e:
            raise LLMError(f"Gemini API error: {str(e)}")

    def _stream_gemini(self, system_prompt: str, user_prompt: str) -> Generator[str, None, None]:
        api_key = self.config.get_api_key("gemini")
        if not api_key:
            raise LLMError("Gemini API key not found. Set GEMINI_API_KEY or run `shx config`.")
        try:
            from google import genai
            client = genai.Client(api_key=api_key)
            model_name = self.config.get_model("gemini")
            response_stream = client.models.generate_content_stream(
                model=model_name,
                contents=user_prompt,
                config={"system_instruction": system_prompt},
            )
            for chunk in response_stream:
                if chunk.text:
                    yield chunk.text
        except LLMError:
            raise
        except Exception as e:
            raise LLMError(f"Gemini stream error: {str(e)}")

    # ---- OpenAI / Groq / Ollama Provider ----
    def _get_openai_client(self, provider: str):
        from openai import OpenAI
        model = self.config.get_model(provider)

        if provider == "ollama":
            base_url = self.config.ollama_base_url
            return OpenAI(base_url=base_url, api_key="ollama"), model

        api_key = self.config.get_api_key(provider)
        if not api_key:
            env_name = f"{provider.upper()}_API_KEY"
            display_name = "OpenAI" if provider == "openai" else provider.capitalize()
            raise LLMError(
                f"{display_name} API key not found.\n"
                f"Set it via `export {env_name}='your-key'` or run `shx config`."
            )

        if provider == "groq":
            return OpenAI(base_url="https://api.groq.com/openai/v1", api_key=api_key), model

        return OpenAI(api_key=api_key), model

    def _call_openai_compatible(
        self,
        provider: str,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 250,
    ) -> str:
        client, model = self._get_openai_client(provider)
        try:
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.1,
                max_tokens=max_tokens,
            )
            return response.choices[0].message.content or ""
        except LLMError:
            raise
        except Exception as e:
            raise LLMError(f"{provider.capitalize()} API error: {str(e)}")

    def _stream_openai_compatible(
        self,
        provider: str,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 500,
    ) -> Generator[str, None, None]:
        client, model = self._get_openai_client(provider)
        try:
            response_stream = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.1,
                max_tokens=max_tokens,
                stream=True,
            )
            for chunk in response_stream:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if delta and delta.content:
                    yield delta.content
        except LLMError:
            raise
        except Exception as e:
            raise LLMError(f"{provider.capitalize()} stream error: {str(e)}")

    # ---- JSON Extraction ----
    def _parse_suggestion_json(self, raw_text: str) -> CommandSuggestion:
        """Extract and validate JSON response, rejecting invalid types or prose refusals."""
        cleaned = strip_reasoning_blocks(raw_text).strip()

        # Remove Markdown code fences if present
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
            cleaned = re.sub(r"\s*```$", "", cleaned)
            cleaned = cleaned.strip()

        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1:
            candidate = cleaned[start: end + 1]
            try:
                data = json.loads(candidate)
                if isinstance(data, dict):
                    cmd_val = data.get("command")
                    if isinstance(cmd_val, str) and cmd_val.strip():
                        raw_breakdown = data.get("flags_breakdown") or []
                        breakdown = []
                        if isinstance(raw_breakdown, list):
                            for item in raw_breakdown:
                                if isinstance(item, dict):
                                    breakdown.append(
                                        FlagExplanation(
                                            flag=str(item.get("flag", "")),
                                            description=str(item.get("description", "")),
                                        )
                                    )
                                elif isinstance(item, str) and item.strip():
                                    breakdown.append(
                                        FlagExplanation(flag=item.strip(), description="")
                                    )
                        return CommandSuggestion(
                            command=cmd_val.strip(),
                            summary=str(data.get("summary") or ""),
                            flags_breakdown=breakdown,
                            notes=str(data.get("notes") or ""),
                            raw_response=raw_text,
                        )
            except Exception:
                pass

        # Fallback parsing: only allow single clean line that is not prose and not broken JSON
        non_empty = [l.strip() for l in cleaned.splitlines() if l.strip()]
        if len(non_empty) == 1:
            single = non_empty[0]
            if single.startswith("```") and single.endswith("```"):
                single = single[3:-3].strip()
            single = re.sub(r"^`+|`+$", "", single).strip()
            if not (single.startswith("{") or single.startswith("[")):
                prose_starters = (
                    "i am", "i cannot", "i can't", "sorry",
                    "here is", "as an ai", "sure", "certainly"
                )
                if not single.lower().startswith(prose_starters):
                    return CommandSuggestion(
                        command=single,
                        summary="Synthesized shell command",
                        flags_breakdown=[],
                        notes="",
                        raw_response=raw_text,
                    )

        raise LLMError("Model returned an unparseable response")

    def _parse_commit_json(self, raw_text: str) -> CommitMessage:
        """Extract and validate commit message JSON."""
        cleaned = strip_reasoning_blocks(raw_text).strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
            cleaned = re.sub(r"\s*```$", "", cleaned)
            cleaned = cleaned.strip()

        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1:
            candidate = cleaned[start : end + 1]
            try:
                data = json.loads(candidate)
                if isinstance(data, dict):
                    title = str(data.get("title") or "").strip()
                    raw_body = data.get("body") or []
                    body_bullets = []
                    if isinstance(raw_body, list):
                        for b in raw_body:
                            if isinstance(b, str) and b.strip():
                                body_bullets.append(b.strip())
                    elif isinstance(raw_body, str) and raw_body.strip():
                        body_bullets = [
                            line.strip().lstrip("-* ")
                            for line in raw_body.splitlines()
                            if line.strip()
                        ]

                    if title:
                        return CommitMessage(title=title, body=body_bullets)
            except Exception:
                pass

        # Fallback parsing: if model returned markdown or plaintext
        lines = [l.strip() for l in cleaned.splitlines() if l.strip()]
        if lines:
            first_line = re.sub(r"^#+\s*", "", lines[0]).strip()
            rest = [
                l.lstrip("-* ").strip()
                for l in lines[1:]
                if l.strip() and not l.startswith("```")
            ]
            return CommitMessage(title=first_line, body=rest)

        raise LLMError("Failed to parse commit message from model response")

    def _parse_conflict_json(self, raw_text: str) -> ConflictResolution:
        """Extract and validate merge conflict resolution JSON."""
        cleaned = strip_reasoning_blocks(raw_text).strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
            cleaned = re.sub(r"\s*```$", "", cleaned)
            cleaned = cleaned.strip()

        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1:
            candidate = cleaned[start : end + 1]
            try:
                data = json.loads(candidate)
                if isinstance(data, dict):
                    res_code = data.get("resolution_code")
                    if isinstance(res_code, str):
                        return ConflictResolution(
                            explanation_ours=str(data.get("explanation_ours") or ""),
                            explanation_theirs=str(data.get("explanation_theirs") or ""),
                            resolution_code=res_code,
                            reasoning=str(data.get("reasoning") or ""),
                        )
            except Exception:
                pass

        raise LLMError("Failed to parse conflict resolution from model response")

