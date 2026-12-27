"""
Centralized LLM Service with Audit Logging

This module provides:
- Unified interface for all LLM operations
- Audit logging with model_call_logs persistence
- Prompt template management
- Output parsing integration
- Support for both sync and streaming responses
- stream_generate() async iterator contract with StreamingNotSupportedError
"""

import asyncio
import hashlib
import json
import logging
import os
import time
import uuid
from abc import ABC, abstractmethod
from typing import Any, AsyncGenerator, Dict, List, Optional, Union

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)
_TIMEOUT_UNSET = object()


class LLMMessage(BaseModel):
    """A single message in an LLM conversation."""
    role: str
    content: str


class LLMResponse(BaseModel):
    """Standardized LLM response."""
    content: str
    model: str
    usage: Dict[str, int] = Field(default_factory=dict)
    finish_reason: str = "stop"


class LLMCallLog(BaseModel):
    """Log entry for a model call."""
    log_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    session_id: Optional[str] = None
    turn_no: int = 0
    prompt_template_id: Optional[str] = None
    input_hash: str = ""
    prompt_content: str = ""
    response_content: str = ""
    # None means "no model answered"; an error log must not claim the configured
    # model, because the paid-acceptance identity check reads this column.
    model: Optional[str] = None
    provider: str = ""
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_estimate: float = 0.0
    error: Optional[str] = None
    created_at: str = Field(default_factory=lambda: str(uuid.uuid4()))


class StreamingNotSupportedError(Exception):
    """Raised when the LLM provider does not support streaming generation."""
    pass


def _flatten_openai_usage(usage: Any) -> Dict[str, int]:
    """Flatten an OpenAI-compatible usage object into plain integer counts.

    The frozen contract names the fields it bills, so the adapter must not drop
    the cache and reasoning detail objects: they are flattened to
    ``cached_tokens`` / ``reasoning_tokens`` when the provider reports them.
    """
    if usage is None:
        return {}
    flattened: Dict[str, int] = {}
    for name in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = getattr(usage, name, None)
        if isinstance(value, int) and not isinstance(value, bool):
            flattened[name] = value
    for detail_name, field in (
        ("prompt_tokens_details", "cached_tokens"),
        ("completion_tokens_details", "reasoning_tokens"),
    ):
        detail = getattr(usage, detail_name, None)
        value = getattr(detail, field, None) if detail is not None else None
        if isinstance(value, int) and not isinstance(value, bool):
            flattened[field] = value
    return flattened


class LLMProvider(ABC):
    """Abstract base class for LLM providers."""
    
    @abstractmethod
    async def generate(
        self,
        messages: List[LLMMessage],
        temperature: float = 0.7,
        max_tokens: int = 1000,
        **kwargs
    ) -> LLMResponse:
        """Generate a complete response."""
        pass
    
    @abstractmethod
    async def generate_stream(
        self,
        messages: List[LLMMessage],
        temperature: float = 0.7,
        max_tokens: int = 1000,
        **kwargs
    ) -> AsyncGenerator[str, None]:
        """Generate a streaming response."""
        pass

    async def stream_generate(
        self,
        messages: List[LLMMessage],
        template_id: Optional[str] = None,
        session_id: Optional[str] = None,
        turn_no: Optional[int] = None,
        temperature: float = 0.8,
        max_tokens: int = 500,
    ) -> AsyncGenerator[str, None]:
        """Stream generation from the LLM provider.

        Yields text chunks as they become available.
        Raises StreamingNotSupportedError if provider cannot stream.
        """
        raise StreamingNotSupportedError(
            f"{type(self).__name__} does not support streaming"
        )
        yield  # noqa: unreachable — makes this an async generator


class OpenAIProvider(LLMProvider):
    """OpenAI-compatible provider."""

    def __init__(self, api_key: Optional[str] = None, model: str = "gpt-4o", base_url: Optional[str] = None, temperature: Optional[float] = None, max_tokens: Optional[int] = None, timeout: float = 30.0):
        self.api_key = api_key or os.getenv("OPENAI_API_KEY")
        self.model = model
        self.base_url = base_url
        self.timeout = timeout
        self._client = None
        self._client_loop: Optional[asyncio.AbstractEventLoop] = None

    @staticmethod
    def _current_loop() -> Optional[asyncio.AbstractEventLoop]:
        try:
            return asyncio.get_running_loop()
        except RuntimeError:
            return None

    def _build_http_client(self, openai_module: Any) -> Any:
        """Create an async HTTP client we own and can close explicitly.

        ``openai.AsyncOpenAI`` otherwise wraps its internal ``httpx.AsyncClient``
        in a subclass whose ``__del__`` schedules ``aclose()`` on whichever loop
        happens to be running when the client is collected. When a short-lived
        loop has already stopped, that scheduled task fails with
        ``RuntimeError('Event loop is closed')`` and is reported as
        "Task exception was never retrieved". Supplying our own client keeps the
        lifecycle explicit and bound to the current event loop.
        """
        client_factory = getattr(openai_module, "DefaultAsyncHttpxClient", None)
        if client_factory is not None:
            return client_factory(timeout=self.timeout)

        import httpx

        return httpx.AsyncClient(
            timeout=self.timeout,
            follow_redirects=True,
            limits=httpx.Limits(max_connections=1000, max_keepalive_connections=100),
        )

    def _get_client(self):
        loop = self._current_loop()
        if self._client is not None:
            if self._client_loop is loop and (loop is None or not loop.is_closed()):
                return self._client
            # The cached client is bound to another (possibly already closed)
            # event loop. Drop it rather than reusing it from this loop.
            self._client = None
            self._client_loop = None

        try:
            import openai
            kwargs: Dict[str, Any] = {
                "api_key": self.api_key,
                "timeout": self.timeout,
                # A reservation covers exactly one provider attempt.
                "max_retries": 0,
                "http_client": self._build_http_client(openai),
            }
            if self.base_url:
                kwargs["base_url"] = self.base_url
            self._client = openai.AsyncOpenAI(**kwargs)
            self._client_loop = loop
        except ImportError:
            raise ImportError("openai package required for OpenAIProvider")
        return self._client

    async def aclose(self) -> None:
        """Close the cached provider client on the event loop that owns it."""
        client = self._client
        client_loop = self._client_loop
        self._client = None
        self._client_loop = None
        if client is None:
            return

        loop = self._current_loop()
        if client_loop is not None and loop is not client_loop:
            # The client belongs to a different event loop; awaiting its close
            # here would raise "Event loop is closed".
            return

        close = getattr(client, "close", None)
        if close is None:
            return
        try:
            await close()
        except RuntimeError:
            # Best-effort cleanup: the owning loop may already be closed.
            pass
    
    async def generate(
        self,
        messages: List[LLMMessage],
        temperature: float = 0.7,
        max_tokens: int = 1000,
        **kwargs
    ) -> LLMResponse:
        client = self._get_client()
        
        response = await client.chat.completions.create(
            model=self.model,
            messages=[{"role": m.role, "content": m.content} for m in messages],
            temperature=temperature,
            max_tokens=max_tokens,
        )
        
        return LLMResponse(
            content=response.choices[0].message.content or "",
            model=response.model,
            usage=_flatten_openai_usage(response.usage),
            finish_reason=response.choices[0].finish_reason or "stop",
        )
    
    async def generate_stream(
        self,
        messages: List[LLMMessage],
        temperature: float = 0.7,
        max_tokens: int = 1000,
        **kwargs
    ) -> AsyncGenerator[str, None]:
        client = self._get_client()
        
        stream = await client.chat.completions.create(
            model=self.model,
            messages=[{"role": m.role, "content": m.content} for m in messages],
            temperature=temperature,
            max_tokens=max_tokens,
            stream=True,
        )
        
        async for chunk in stream:
            if chunk.choices and chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content


class MockLLMProvider(LLMProvider):
    """Mock provider for testing - no API keys required."""
    
    def __init__(self, responses: Optional[Dict[str, str]] = None):
        self.responses = responses or {}
        self.call_count = 0
        self.model = "mock-model"
    
    def _get_response(self, messages: List[LLMMessage]) -> str:
        """Get a mock response based on message content."""
        content = " ".join(m.content for m in messages)
        content_lower = content.lower()
        
        # Check for predefined responses
        for key, response in self.responses.items():
            if key.lower() in content_lower:
                return response
        
        # Default responses based on content patterns
        # English keywords: narrate, describe, narration
        # Chinese keywords: 叙述, 描述, 场景, 叙事, 描写, 讲述
        if (any(kw in content_lower for kw in ["narrate", "describe", "narration"]) or
            any(kw in content for kw in ["叙述", "描述", "场景", "叙事", "描写", "讲述"])):
            return "古老的山门广场铺满了青石板，岁月在上面留下了深深的痕迹。远处传来钟声，回荡在山谷之间。"
        # English keywords: npc, decision, action
        # Chinese keywords: NPC, 决定, 动作
        elif (any(kw in content_lower for kw in ["npc", "decision", "action"]) or
              any(kw in content for kw in ["决定", "动作"])):
            return json.dumps({
                "action_type": "observe",
                "target": "player",
                "summary": "NPC observes the player curiously",
                "confidence": 0.8
            })
        elif "intent" in content_lower or "parse" in content_lower:
            return json.dumps({
                "intent_type": "explore",
                "target": "surroundings",
                "risk_level": "low"
            })
        elif "summary" in content_lower:
            return "The player explored the area and discovered ancient ruins."
        elif "lore" in content_lower:
            return json.dumps({
                "discovered": True,
                "lore_id": "ancient_ruins",
                "description": "These ruins date back to the First Dynasty."
            })
        else:
            return "Mock LLM response for: " + content[:50]
    
    async def generate(
        self,
        messages: List[LLMMessage],
        temperature: float = 0.7,
        max_tokens: int = 1000,
        **kwargs
    ) -> LLMResponse:
        self.call_count += 1
        content = self._get_response(messages)
        
        return LLMResponse(
            content=content,
            model=self.model,
            usage={"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            finish_reason="stop",
        )
    
    async def generate_stream(
        self,
        messages: List[LLMMessage],
        temperature: float = 0.7,
        max_tokens: int = 1000,
        **kwargs
    ) -> AsyncGenerator[str, None]:
        self.call_count += 1
        content = self._get_response(messages)
        
        # Simulate streaming by yielding word by word
        words = content.split()
        for word in words:
            yield word + " "

    async def stream_generate(
        self,
        messages: List[LLMMessage],
        template_id: Optional[str] = None,
        session_id: Optional[str] = None,
        turn_no: Optional[int] = None,
        temperature: float = 0.8,
        max_tokens: int = 500,
    ) -> AsyncGenerator[str, None]:
        full_text = (
            "凌月站在试炼堂门口，目光如炬。\n\n"
            "她缓缓开口：\"师弟，你终于来了。\"\n\n"
            "周围的灵气开始涌动。"
        )
        chunk_size = 10
        for i in range(0, len(full_text), chunk_size):
            yield full_text[i:i + chunk_size]
            await asyncio.sleep(0.01)


class PromptTemplate:
    """Template for LLM prompts with variable substitution."""
    
    def __init__(self, template_id: str, template: str, description: str = ""):
        self.template_id = template_id
        self.template = template
        self.description = description
        self._variables = self._extract_variables()
    
    def _extract_variables(self) -> List[str]:
        """Extract variable names from template."""
        import re
        pattern = r'\{(\w+)\}'
        return list(set(re.findall(pattern, self.template)))
    
    def render(self, **kwargs) -> str:
        """Render template with variables."""
        result = self.template
        for key, value in kwargs.items():
            placeholder = f"{{{key}}}"
            if placeholder in result:
                result = result.replace(placeholder, str(value))
        return result
    
    @property
    def variables(self) -> List[str]:
        return self._variables


# Standard prompt templates
NARRATION_PROMPT_TEMPLATE = PromptTemplate(
    template_id="narration_v1",
    description="Generate narrative text for the player",
    template="""你是一个文字RPG的叙事者。请根据以下信息生成一段引人入胜的叙事文本。

场景信息：
{scene_info}

玩家状态：
{player_state}

最近事件：
{recent_events}

玩家行动：{player_action}

文风要求：{style}

要求：
1. 只描述玩家可以看到的信息
2. 不要泄露隐藏的秘密
3. 保持文风一致
4. 营造适当的氛围"""
)

NPC_DECISION_PROMPT_TEMPLATE = PromptTemplate(
    template_id="npc_decision_v1",
    description="Generate NPC decision based on context",
    template="""你是NPC {npc_name}，请根据以下信息决定你的行动。

性格：{personality}
目标：{goals}
当前情绪：{mood}

已知信息：
{known_facts}

当前场景：
{scene_context}

请输出JSON格式：
{{
    "action_type": "行动类型",
    "target": "目标",
    "summary": "行动描述",
    "confidence": 0.8
}}"""
)

INTENT_PARSING_PROMPT_TEMPLATE = PromptTemplate(
    template_id="intent_parsing_v1",
    description="Parse player input into structured intent",
    template="""解析玩家输入的行动意图。

玩家输入：{player_input}

请输出JSON格式：
{{
    "intent_type": "意图类型（move/talk/attack/inspect/interact/idle）",
    "target": "目标对象",
    "risk_level": "风险等级（low/medium/high）"
}}"""
)

SUMMARY_PROMPT_TEMPLATE = PromptTemplate(
    template_id="summary_v1",
    description="Generate summary of recent events",
    template="""请为以下游戏事件生成简洁摘要。

时间范围：{time_range}
事件：
{events}

要求：
1. 客观简洁
2. 突出关键事件
3. 不超过3句话"""
)

LORE_DISCOVERY_PROMPT_TEMPLATE = PromptTemplate(
    template_id="lore_discovery_v1",
    description="Generate lore discovery based on clues",
    template="""玩家发现了新的世界观信息。

已知信息：
{known_lore}

新线索：
{new_clues}

请输出JSON格式：
{{
    "discovered": true/false,
    "lore_id": "知识ID",
    "description": "知识描述"
}}"""
)


class LLMService:
    """
    Centralized LLM service with audit logging.
    
    This service:
    - Manages LLM provider lifecycle
    - Provides prompt template management
    - Logs all calls to model_call_logs
    - Integrates with output parsers
    """
    
    def __init__(
        self,
        provider: Optional[LLMProvider] = None,
        db_session: Optional[Any] = None,
    ):
        self._provider = provider
        self._db_session = db_session
        self._templates: Dict[str, PromptTemplate] = {}
        self._call_logs: List[LLMCallLog] = []
        self._register_default_templates()
    
    def _register_default_templates(self):
        """Register default prompt templates."""
        templates = [
            NARRATION_PROMPT_TEMPLATE,
            NPC_DECISION_PROMPT_TEMPLATE,
            INTENT_PARSING_PROMPT_TEMPLATE,
            SUMMARY_PROMPT_TEMPLATE,
            LORE_DISCOVERY_PROMPT_TEMPLATE,
        ]
        for template in templates:
            self._templates[template.template_id] = template
    
    def set_provider(self, provider: LLMProvider):
        """Set the LLM provider."""
        self._provider = provider
    
    def register_template(self, template: PromptTemplate):
        """Register a custom prompt template."""
        self._templates[template.template_id] = template
    
    def get_template(self, template_id: str) -> Optional[PromptTemplate]:
        """Get a prompt template by ID."""
        return self._templates.get(template_id)
    
    def _compute_input_hash(self, prompt: str) -> str:
        """Compute hash of input for auditing."""
        return hashlib.sha256(prompt.encode()).hexdigest()[:16]
    
    def _estimate_cost(
        self,
        model: str,
        input_tokens: int,
        output_tokens: int,
    ) -> float:
        """Estimate cost of the API call."""
        # Simple cost estimation (can be refined with actual pricing)
        pricing = {
            "gpt-4o": {"input": 0.005, "output": 0.015},
            "gpt-4": {"input": 0.03, "output": 0.06},
            "gpt-3.5-turbo": {"input": 0.0015, "output": 0.002},
            "mock-model": {"input": 0, "output": 0},
        }
        
        model_pricing = pricing.get(model, pricing["gpt-3.5-turbo"])
        input_cost = (input_tokens / 1000) * model_pricing["input"]
        output_cost = (output_tokens / 1000) * model_pricing["output"]
        
        return round(input_cost + output_cost, 6)

    def _prepare_provider_dispatch(
        self,
        messages,
        max_tokens: int,
        purpose: str,
        timeout_override=_TIMEOUT_UNSET,
    ):
        """Fail closed before dispatch when a configured hard ledger cannot reserve."""
        from ..core.cost_ledger import (
            CostLedgerError,
            acceptance_mode_enabled,
            chat_input_admission_estimate,
            frozen_dispatch_rates,
            ledger_from_env,
            reserve_for_dispatch,
            verified_model_context,
        )
        from ..core.request_deadline import remaining_provider_timeout

        provider_model = getattr(self._provider, "model", None)
        provider_type = self._provider.__class__.__name__
        provider_base_url = getattr(self._provider, "base_url", None)
        # One immutable contract snapshot per dispatch: reservation, authorization
        # and settlement must never read different versions of the file.
        try:
            from ..core.provider_contract import ProviderContractError, contract_from_env

            contract_snapshot = contract_from_env()
        except ProviderContractError as exc:
            raise CostLedgerError(exc.code, exc.message) from exc
        configured_timeout = (
            getattr(self._provider, "timeout", None)
            if timeout_override is _TIMEOUT_UNSET
            else timeout_override
        )

        # Check the active phase before any reservation or provider activity.
        remaining_provider_timeout(configured_timeout)
        ledger = ledger_from_env()
        if ledger is None:
            if contract_snapshot is not None:
                # A frozen contract authorizes paid identity/billing; without a
                # ledger nothing would bound the spend, so refuse instead.
                raise CostLedgerError(
                    "COST_LEDGER_REQUIRED",
                    "a frozen provider contract requires COST_LEDGER_PATH to bound spending",
                )
            return ledger, None, None, None, configured_timeout, None

        input_estimate_cap, rate_in, rate_out = frozen_dispatch_rates(
            provider_model,
            provider_type=provider_type,
            provider_base_url=provider_base_url,
            contract=contract_snapshot,
        )
        input_estimate = chat_input_admission_estimate(messages)
        if input_estimate > input_estimate_cap:
            raise CostLedgerError(
                "COST_LEDGER_INPUT_TOO_LARGE",
                f"input-admission estimate {input_estimate} exceeds configured cap {input_estimate_cap}; refusing dispatch",
            )

        acceptance = acceptance_mode_enabled()
        model_context = (
            verified_model_context(provider_model, contract=contract_snapshot) if acceptance else None
        )
        if acceptance:
            if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens <= 0:
                raise CostLedgerError("COST_LEDGER_AMOUNT", "max_tokens must be a positive integer")
            if max_tokens > model_context["max_output_tokens"]:
                raise CostLedgerError(
                    "COST_LEDGER_OUTPUT_TOO_LARGE",
                    f"requested max_tokens {max_tokens} exceeds verified snapshot limit {model_context['max_output_tokens']}",
                )
            input_tokens_budgeted = model_context["context_window_tokens"]
            output_tokens_budgeted = max_tokens
            if (
                contract_snapshot is not None
                and contract_snapshot.reasoning_tokens_included is False
                and contract_snapshot.max_reasoning_tokens
            ):
                # Reasoning is billed on top of the visible output, so the
                # reservation must cover both caps.
                output_tokens_budgeted = max_tokens + contract_snapshot.max_reasoning_tokens
        else:
            input_tokens_budgeted = input_estimate
            output_tokens_budgeted = max_tokens

        # Keep the old authorization shape for non-acceptance ledgers so those
        # deployments retain their existing byte-estimate behavior. Acceptance
        # has a separate versioned contract bound to the exact snapshot provenance.
        if acceptance:
            authorization = {
                "acceptance_mode": True,
                "authorization_version": 2,
                "input_admission_estimate_cap": input_estimate_cap,
                "input_admission_estimator": "utf8-bytes-plus-heuristic-framing-v1",
                "rate_in_yuan_per_1k": rate_in,
                "rate_out_yuan_per_1k": rate_out,
                "model_snapshot": model_context["snapshot_id"],
                "verified_model_context": model_context,
            }
            if contract_snapshot is not None:
                # Version 3 binds the ledger to the exact frozen contract:
                # provider, endpoint, model, rates and the contract digest.
                authorization.update({
                    "authorization_version": 3,
                    "provider_id": contract_snapshot.provider_id,
                    "endpoint": contract_snapshot.endpoint,
                    "contract_sha256": contract_snapshot.contract_sha256,
                    "pricing_source": f"frozen-contract:{contract_snapshot.retrieved_at}",
                })
        else:
            authorization = {
                "acceptance_mode": False,
                "input_token_cap": input_estimate_cap,
                "rate_in_yuan_per_1k": rate_in,
                "rate_out_yuan_per_1k": rate_out,
                "model": None,
            }
        reservation_id = reserve_for_dispatch(
            ledger,
            input_tokens_upper=input_tokens_budgeted,
            max_output_tokens=output_tokens_budgeted,
            rate_in_yuan_per_1k=rate_in,
            rate_out_yuan_per_1k=rate_out,
            purpose=purpose,
            authorization=authorization,
            min_charge_yuan=(
                contract_snapshot.min_charge_yuan
                if contract_snapshot is not None and contract_snapshot.min_charge_yuan
                else 0.0
            ),
        )
        return ledger, reservation_id, rate_in, rate_out, configured_timeout, contract_snapshot

    @staticmethod
    def _remaining_dispatch_timeout(configured_timeout, ledger, reservation_id):
        from ..core.request_deadline import RequestDeadlineExceeded, remaining_provider_timeout

        try:
            return remaining_provider_timeout(configured_timeout)
        except Exception as exc:
            # This reservation is durably released only because dispatch has not
            # begun. Once the provider coroutine is entered, usage is unknown on
            # timeout/cancellation and the reservation stays held.
            if ledger is not None and reservation_id is not None:
                reason = (
                    "request_deadline_before_dispatch"
                    if isinstance(exc, RequestDeadlineExceeded)
                    else "pre_dispatch_timeout_rejected"
                )
                ledger.rollback(reservation_id, reason=reason)
            raise
    
    def _persist_call_log(self, log: LLMCallLog):
        """Persist call log to database if available.

        Model-call auditing is an audit-class write: when it fails the turn keeps
        going, and it must never take transaction control away from the owner of the
        turn's unit of work. ``TurnUnitOfWork(guard_commits=True)`` replaces
        ``Session.commit`` with ``flush`` but does *not* guard ``rollback``, and this
        service holds the very same managed Session as the turn service
        (``turn_service`` passes ``db_session=db``). An unguarded ``rollback()`` here
        would therefore discard the whole turn's facts while swallowing the exception,
        and the turn would go on to commit a partial result. Inside a managed turn UoW
        the failure is downgraded to a log entry instead: the pending turn work stays
        in the transaction, and rolling back remains the UoW owner's decision.
        Outside a managed UoW the previous behaviour is unchanged, because there the
        Session belongs to this service and a failed insert would otherwise poison it.
        """
        db_error = None
        if self._db_session is not None:
            # Imported lazily: ``llm.service`` is imported by ``llm.proposal_pipeline``,
            # which ``core/__init__`` pulls in, so a module-level import of the core
            # package would be circular.
            from ..core.turn_unit_of_work import is_managed

            managed = is_managed(self._db_session)
            try:
                buffer = self._db_session.info.get("turn_write_buffer") if managed else None
                request_payload = {"prompt": log.prompt_content} if log.prompt_content else None
                response_payload = {"content": log.response_content} if log.response_content else None
                if buffer is not None:
                    buffer.add_model_call_log(
                        id=log.log_id, session_id=log.session_id, turn_no=log.turn_no,
                        provider=log.provider, model_name=log.model,
                        prompt_type=log.prompt_template_id,
                        input_tokens=log.input_tokens, output_tokens=log.output_tokens,
                        cost_estimate=log.cost_estimate, latency_ms=log.latency_ms,
                        request_payload=request_payload, response_payload=response_payload,
                    )
                else:
                    from ..storage.models import ModelCallLogModel
                    db_log = ModelCallLogModel(
                        id=log.log_id,
                        session_id=log.session_id,
                        turn_no=log.turn_no,
                        provider=log.provider,
                        model_name=log.model,
                        prompt_type=log.prompt_template_id,
                        input_tokens=log.input_tokens,
                        output_tokens=log.output_tokens,
                        cost_estimate=log.cost_estimate,
                        latency_ms=log.latency_ms,
                        request_payload=request_payload,
                        response_payload=response_payload,
                    )
                    self._db_session.add(db_log)
                    self._db_session.commit()
            except Exception as e:
                db_error = str(e)
                if managed:
                    # Never roll back a transaction this service does not own. The
                    # failure still surfaces: the turn's next database operation sees
                    # the poisoned transaction and the turn's UoW rolls the whole turn
                    # back, so no partial turn is ever committed silently.
                    logger.warning(
                        "Model call audit persistence failed inside a managed turn; "
                        "leaving transaction control to the turn unit of work: %s",
                        db_error,
                    )
                else:
                    try:
                        self._db_session.rollback()
                    except Exception:
                        pass
        
        self._call_logs.append(log)
        
        if db_error:
            log.error = f"DB persistence failed: {db_error}"
            if self._db_session is not None:
                print(f"Failed to persist call log: {db_error}")
    
    async def generate(
        self,
        messages: List[LLMMessage],
        template_id: Optional[str] = None,
        session_id: Optional[str] = None,
        turn_no: int = 0,
        temperature: float = 0.7,
        max_tokens: int = 1000,
        **kwargs
    ) -> LLMResponse:
        """
        Generate LLM response with audit logging.
        
        Args:
            messages: List of messages for the conversation
            template_id: Optional prompt template ID for tracking
            session_id: Optional session ID for context
            turn_no: Current turn number
            temperature: Sampling temperature
            max_tokens: Maximum tokens to generate
            
        Returns:
            LLMResponse with content and metadata
        """
        if self._provider is None:
            raise ValueError("No LLM provider configured")
        
        # Prepare prompt for hashing
        prompt_content = "\n".join(f"{m.role}: {m.content}" for m in messages)
        input_hash = self._compute_input_hash(prompt_content)
        
        from ..core.cost_ledger import (
            CostLedgerError,
            acceptance_mode_enabled,
            actual_cost_yuan,
            actual_cost_yuan_from_contract,
        )

        ledger, reservation_id, rate_in, rate_out, configured_timeout, contract = self._prepare_provider_dispatch(
            messages,
            max_tokens,
            purpose=f"llm_generate:{template_id or 'adhoc'}:{session_id or 'none'}:{turn_no}",
            timeout_override=kwargs.get("timeout", _TIMEOUT_UNSET),
        )
        # Recheck immediately before entering the provider coroutine. If time ran
        # out after reservation but before dispatch, release only this unsent call.
        dispatch_timeout = self._remaining_dispatch_timeout(configured_timeout, ledger, reservation_id)
        settlement_attempted = False

        # Start timing
        start_time = time.time()
        
        try:
            provider_call = self._provider.generate(
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                **kwargs
            )
            response = (
                await asyncio.wait_for(provider_call, timeout=dispatch_timeout)
                if dispatch_timeout is not None
                else await provider_call
            )
            if ledger is not None and reservation_id is not None:
                # A frozen provider contract owns the identity and usage mapping;
                # without one the legacy exact-model check still applies.
                from ..core.provider_contract import ProviderContractError, normalize_usage
                if contract is None and acceptance_mode_enabled() and response.model != getattr(self._provider, "model", None):
                    settlement_attempted = True
                    ledger.settle(
                        reservation_id,
                        None,
                        block_reason="provider_response_model_mismatch",
                    )
                    raise CostLedgerError(
                        "COST_LEDGER_MODEL_MISMATCH",
                        "provider response model differs from the exact acceptance model",
                    )
                if contract is not None and response.model not in contract.response_model_ids:
                    settlement_attempted = True
                    ledger.settle(
                        reservation_id,
                        None,
                        block_reason="provider_response_model_mismatch",
                    )
                    raise CostLedgerError(
                        "COST_LEDGER_MODEL_MISMATCH",
                        "provider response model is outside the frozen contract mapping",
                    )
                actual = None
                if contract is not None:
                    try:
                        billed_usage = normalize_usage(response.usage or {}, contract)
                    except ProviderContractError as exc:
                        settlement_attempted = True
                        ledger.settle(reservation_id, None, block_reason="provider_usage_unknown")
                        raise CostLedgerError(exc.code, exc.message) from exc
                    actual = actual_cost_yuan_from_contract(billed_usage, contract=contract)
                else:
                    actual = actual_cost_yuan(
                        response.usage,
                        rate_in_yuan_per_1k=rate_in,
                        rate_out_yuan_per_1k=rate_out,
                    )
                settlement_attempted = True
                ledger.settle(reservation_id, actual)
            
            # Calculate latency
            latency_ms = int((time.time() - start_time) * 1000)
            
            # Create call log
            log = LLMCallLog(
                session_id=session_id,
                turn_no=turn_no,
                prompt_template_id=template_id,
                input_hash=input_hash,
                prompt_content=prompt_content[:1000],  # Truncate for storage
                response_content=response.content[:1000],  # Truncate for storage
                model=response.model,
                provider=self._provider.__class__.__name__,
                latency_ms=latency_ms,
                input_tokens=response.usage.get("prompt_tokens", 0),
                output_tokens=response.usage.get("completion_tokens", 0),
                cost_estimate=self._estimate_cost(
                    response.model,
                    response.usage.get("prompt_tokens", 0),
                    response.usage.get("completion_tokens", 0),
                ),
            )
            
            # Persist log
            self._persist_call_log(log)
            
            return response
            
        except (asyncio.CancelledError, GeneratorExit):
            # Cancellation and generator close are not ``Exception`` subclasses.
            # The dispatch may have reached the provider, so the reservation must
            # be settled as unknown before the cancellation propagates.
            if ledger is not None and reservation_id is not None and not settlement_attempted:
                try:
                    ledger.settle(reservation_id, None)
                except Exception:
                    logger.exception("Unable to persist unknown provider usage after cancellation")
            raise
        except Exception as e:
            # Calculate latency even on error
            latency_ms = int((time.time() - start_time) * 1000)
            if ledger is not None and reservation_id is not None and not settlement_attempted:
                # The dispatch may or may not have reached the provider: usage is
                # unknown, so the full reservation stays held (never billed as zero).
                try:
                    ledger.settle(reservation_id, None)
                except Exception:
                    logger.exception("Unable to persist unknown provider usage; reservation remains fail-closed")
            
            # Create error log. No model answered, so the audit must not claim
            # the configured model name: a paid-acceptance identity check reads
            # this column and would otherwise certify a response that never came.
            log = LLMCallLog(
                session_id=session_id,
                turn_no=turn_no,
                prompt_template_id=template_id,
                input_hash=input_hash,
                prompt_content=prompt_content[:1000],
                response_content="",
                model=None,
                provider=self._provider.__class__.__name__,
                latency_ms=latency_ms,
                error=str(e),
            )
            
            # Persist error log
            self._persist_call_log(log)
            
            raise
    
    async def _iterate_with_timeout(self, stream, timeout):
        """Yield provider chunks while enforcing the currently allowed wait."""
        async with asyncio.timeout(timeout):
            async for chunk in stream:
                yield chunk

    async def generate_stream(
        self,
        messages: List[LLMMessage],
        template_id: Optional[str] = None,
        session_id: Optional[str] = None,
        turn_no: int = 0,
        temperature: float = 0.7,
        max_tokens: int = 1000,
        **kwargs
    ) -> AsyncGenerator[str, None]:
        """
        Generate streaming LLM response with audit logging.
        
        Yields text chunks as they are generated.
        Audit log is created after stream completes.
        """
        if self._provider is None:
            raise ValueError("No LLM provider configured")
        
        # Prepare prompt for hashing
        prompt_content = "\n".join(f"{m.role}: {m.content}" for m in messages)
        input_hash = self._compute_input_hash(prompt_content)
        ledger, reservation_id, _, _, configured_timeout, _contract = self._prepare_provider_dispatch(
            messages,
            max_tokens,
            purpose=f"llm_stream:{template_id or 'adhoc'}:{session_id or 'none'}:{turn_no}",
            timeout_override=kwargs.get("timeout", _TIMEOUT_UNSET),
        )
        dispatch_timeout = self._remaining_dispatch_timeout(configured_timeout, ledger, reservation_id)
        settlement_attempted = False

        # Start timing
        start_time = time.time()
        model_name = getattr(self._provider, 'model', 'unknown')
        provider_name = self._provider.__class__.__name__
        
        accumulated_content = []
        
        try:
            provider_stream = self._provider.generate_stream(
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                **kwargs
            )
            async for chunk in self._iterate_with_timeout(provider_stream, dispatch_timeout):
                accumulated_content.append(chunk)
                yield chunk

            if ledger is not None and reservation_id is not None:
                # Streaming exposes no usage metadata: retain the full reservation.
                settlement_attempted = True
                ledger.settle(reservation_id, None)

            # Calculate latency after stream completes
            latency_ms = int((time.time() - start_time) * 1000)
            full_content = "".join(accumulated_content)
            
            # Estimate tokens (rough approximation)
            input_tokens = len(prompt_content) // 4
            output_tokens = len(full_content) // 4
            
            # Create call log
            log = LLMCallLog(
                session_id=session_id,
                turn_no=turn_no,
                prompt_template_id=template_id,
                input_hash=input_hash,
                prompt_content=prompt_content[:1000],
                response_content=full_content[:1000],
                model=model_name,
                provider=provider_name,
                latency_ms=latency_ms,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_estimate=self._estimate_cost(model_name, input_tokens, output_tokens),
            )
            
            # Persist log
            self._persist_call_log(log)
            
        except Exception as e:
            # Calculate latency even on error
            latency_ms = int((time.time() - start_time) * 1000)
            if ledger is not None and reservation_id is not None and not settlement_attempted:
                try:
                    ledger.settle(reservation_id, None)
                except Exception:
                    logger.exception("Unable to persist unknown streaming usage; reservation remains fail-closed")

            # Create error log
            log = LLMCallLog(
                session_id=session_id,
                turn_no=turn_no,
                prompt_template_id=template_id,
                input_hash=input_hash,
                prompt_content=prompt_content[:1000],
                response_content="",
                model=model_name,
                provider=provider_name,
                latency_ms=latency_ms,
                error=str(e),
            )
            
            # Persist error log
            self._persist_call_log(log)
            
            raise
    
    async def stream_generate(
        self,
        messages: List[LLMMessage],
        template_id: Optional[str] = None,
        session_id: Optional[str] = None,
        turn_no: Optional[int] = None,
        temperature: float = 0.8,
        max_tokens: int = 500,
    ) -> AsyncGenerator[str, None]:
        """Generate text via streaming from the LLM provider.

        Delegates to the underlying provider's stream_generate.
        Raises StreamingNotSupportedError if provider cannot stream.
        """
        if self._provider is None:
            raise ValueError("No LLM provider configured")
        ledger, reservation_id, _, _, configured_timeout, _contract = self._prepare_provider_dispatch(
            messages,
            max_tokens,
            purpose=f"llm_stream_generate:{template_id or 'adhoc'}:{session_id or 'none'}:{turn_no}",
        )
        dispatch_timeout = self._remaining_dispatch_timeout(configured_timeout, ledger, reservation_id)
        settlement_attempted = False
        try:
            provider_stream = self._provider.stream_generate(
                messages=messages,
                template_id=template_id,
                session_id=session_id,
                turn_no=turn_no,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            async for chunk in self._iterate_with_timeout(provider_stream, dispatch_timeout):
                yield chunk
            if ledger is not None and reservation_id is not None:
                settlement_attempted = True
                ledger.settle(reservation_id, None)
        except Exception:
            if ledger is not None and reservation_id is not None and not settlement_attempted:
                try:
                    ledger.settle(reservation_id, None)
                except Exception:
                    logger.exception("Unable to persist unknown streaming usage; reservation remains fail-closed")
            raise
    
    async def generate_with_template(
        self,
        template_id: str,
        template_vars: Dict[str, Any],
        session_id: Optional[str] = None,
        turn_no: int = 0,
        system_message: Optional[str] = None,
        **kwargs
    ) -> LLMResponse:
        """
        Generate using a registered prompt template.
        
        Args:
            template_id: ID of the registered template
            template_vars: Variables to substitute in the template
            session_id: Optional session ID
            turn_no: Current turn number
            system_message: Optional system message
            
        Returns:
            LLMResponse
        """
        template = self.get_template(template_id)
        if template is None:
            raise ValueError(f"Template not found: {template_id}")
        
        # Render the template
        prompt = template.render(**template_vars)
        
        # Build messages
        messages = []
        if system_message:
            messages.append(LLMMessage(role="system", content=system_message))
        messages.append(LLMMessage(role="user", content=prompt))
        
        return await self.generate(
            messages=messages,
            template_id=template_id,
            session_id=session_id,
            turn_no=turn_no,
            **kwargs
        )
    
    async def generate_stream_with_template(
        self,
        template_id: str,
        template_vars: Dict[str, Any],
        session_id: Optional[str] = None,
        turn_no: int = 0,
        system_message: Optional[str] = None,
        **kwargs
    ) -> AsyncGenerator[str, None]:
        """
        Generate streaming response using a registered prompt template.
        
        Yields text chunks as they are generated.
        """
        template = self.get_template(template_id)
        if template is None:
            raise ValueError(f"Template not found: {template_id}")
        
        # Render the template
        prompt = template.render(**template_vars)
        
        # Build messages
        messages = []
        if system_message:
            messages.append(LLMMessage(role="system", content=system_message))
        messages.append(LLMMessage(role="user", content=prompt))
        
        async for chunk in self.generate_stream(
            messages=messages,
            template_id=template_id,
            session_id=session_id,
            turn_no=turn_no,
            **kwargs
        ):
            yield chunk
    
    def get_call_logs(
        self,
        session_id: Optional[str] = None,
        turn_no: Optional[int] = None,
    ) -> List[LLMCallLog]:
        """Get call logs, optionally filtered."""
        logs = self._call_logs
        
        if session_id:
            logs = [log for log in logs if log.session_id == session_id]
        
        if turn_no is not None:
            logs = [log for log in logs if log.turn_no == turn_no]
        
        return logs
    
    def get_total_cost(self, session_id: Optional[str] = None) -> float:
        """Get total cost of calls."""
        logs = self.get_call_logs(session_id=session_id)
        return sum(log.cost_estimate for log in logs)
    
    def clear_logs(self):
        """Clear in-memory call logs (for testing)."""
        self._call_logs.clear()


# Global service instance
_llm_service: Optional[LLMService] = None


def get_llm_service(
    provider: Optional[LLMProvider] = None,
    db_session: Optional[Any] = None,
) -> LLMService:
    """Get or create the global LLM service instance."""
    global _llm_service
    
    if _llm_service is None:
        _llm_service = LLMService(provider=provider, db_session=db_session)
    elif provider is not None:
        _llm_service.set_provider(provider)
    
    return _llm_service


def reset_llm_service():
    """Reset the global LLM service (for testing)."""
    global _llm_service
    _llm_service = None
