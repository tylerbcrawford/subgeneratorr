#!/usr/bin/env python3
"""
LLM-powered keyterm generation for Deepgram transcription accuracy.

This module provides intelligent keyterm generation using Large Language Models
(Anthropic Claude, OpenAI GPT, or Google Gemini) to analyze show/movie metadata and generate
contextually relevant keyterms. The model has no search tool: terms come from its training data.
"""

import re
from typing import Any, Dict, List, Optional

from core.llm_providers import MODEL_SPECS, LLMModel, LLMProvider, calculate_cost, call_llm
from core.media_metadata import MediaMetadata, format_metadata_for_prompt
from core.transcribe import KEYTERM_TOKEN_LIMIT, estimate_keyterm_tokens, fit_keyterms

# LLMProvider / LLMModel are imported above and re-exported here for backward
# compatibility — web/app.py and web/tasks.py import them from this module.

# System instruction sent with every keyterm request. Without the last two
# sentences, Claude models hedge on obscure titles: a list, a disclaimer, then
# a second list (_parse_response copes, but a clean reply is cheaper).
KEYTERM_SYSTEM_PROMPT = (
    "You are a helpful assistant that generates keyterm lists for transcription accuracy. "
    "Reply with the comma-separated list only: no preamble, labels, notes or caveats. "
    "If you are unsure of a term, leave it out instead of explaining."
)


# Keyterm generation prompt template for TV shows
KEYTERM_PROMPT_TV_TEMPLATE = """You are assisting with audio transcription accuracy by generating a keyterm list for Deepgram Nova-3 API's keyterm prompting feature.

TASK:
Using what you reliably know about the following TV show, create a focused list of keyterms that will improve transcription accuracy across THE ENTIRE SERIES:

{media_info}

{existing_keyterms_section}

IMPORTANT: Generate keyterms for the ENTIRE SHOW (all seasons/episodes), not just a single episode. The context above helps you identify the correct show, but the keyterms should cover the whole series.

CORE PRINCIPLE:
Every keyterm MUST be a word or phrase that characters actually SAY in dialogue or that a narrator speaks aloud. These keyterms help the speech-to-text engine recognize spoken words — if it wouldn't appear in a subtitle file, it does NOT belong in this list.

ACCURACY:
You cannot look anything up, so rely only on what you know.
- Include a term only if you are confident it belongs to this exact title and is spelled correctly.
- Never invent or guess a name. A wrong name can put words in the subtitles that nobody said.
- If you barely know this title, return only the few terms you are sure of.

KEYTERMS TO IDENTIFY (Priority Order):
1. Character names spoken in dialogue (first names, last names, nicknames, aliases)
   - Full names AND the forms characters actually use: "Heisenberg", "Cap'n Cook", "Skyler"
   - Prioritize names that sound like common words or might be misheard
   - Example: "Gus Fring" (might be heard as "Gus frying")
2. Proper nouns spoken aloud: place names, business names, brand names
   - Example: "Los Pollos Hermanos", "Albuquerque", "Madrigal"
3. Show-specific vocabulary that characters use in dialogue
   - Invented words, jargon, slang, or technical terms specific to the show's world
   - Example: "methylamine", "ricin", "Pollos"
4. Catchphrases, recurring spoken phrases, or proper-noun phrases
   - Example: "Better call Saul", "Yeah, science!"

CRITICAL FORMATTING RULES:
- Proper nouns (names, places, titles): Use appropriate capitalization
  Examples: "Walter White", "Los Pollos Hermanos", "Heisenberg"
- Common nouns and technical terms: Use lowercase
  Examples: "methylamine", "ricin"
- Multi-word phrases: Maintain natural capitalization
  Examples: "New Mexico", "Better call Saul"

WHAT TO AVOID:
- Common English words the speech engine already handles well (e.g., "cartel", "murder", "police", "hospital")
- Thematic or abstract concepts that aren't spoken as specific terms (e.g., "moral ambiguity", "power dynamics")
- Behind-the-scenes or production terminology viewers wouldn't hear in dialogue
- Visual elements, props, or plot devices that aren't referred to by name in speech
- Generic genre terms (e.g., "crime drama", "thriller", "suspense")
- Words that Deepgram's base model already transcribes accurately

QUANTITY LIMIT:
Generate at most 50 terms. There is no minimum: a short, certain list beats a padded one. Every term must be:
- Actually spoken by characters or narrators in the show
- Most likely to be misheard, misspelled, or confused with other words
- Proper nouns, unusual names, or show-specific vocabulary

The 500 token limit means quality over quantity - prioritize terms with highest potential for transcription errors.

OUTPUT FORMAT:
Provide ONLY a simple comma-separated list of keyterms with proper capitalization. Do not include headers, context notes, or explanations.

Example format:
Walter White,Jesse Pinkman,Heisenberg,Gus Fring,Skyler,Hank Schrader,Saul Goodman,Los Pollos Hermanos,Albuquerque,methylamine,ricin,Madrigal,Tuco Salamanca

Generate the keyterm list now."""


# Keyterm generation prompt template for movies
KEYTERM_PROMPT_MOVIE_TEMPLATE = """You are assisting with audio transcription accuracy by generating a keyterm list for Deepgram Nova-3 API's keyterm prompting feature.

TASK:
Using what you reliably know about the following movie, create a focused list of keyterms that will improve transcription accuracy:

{media_info}

{existing_keyterms_section}

CORE PRINCIPLE:
Every keyterm MUST be a word or phrase that characters actually SAY in dialogue or that a narrator speaks aloud. These keyterms help the speech-to-text engine recognize spoken words — if it wouldn't appear in a subtitle file, it does NOT belong in this list.

ACCURACY:
You cannot look anything up, so rely only on what you know.
- Include a term only if you are confident it belongs to this exact title and is spelled correctly.
- Never invent or guess a name. A wrong name can put words in the subtitles that nobody said.
- If you barely know this title, return only the few terms you are sure of.

KEYTERMS TO IDENTIFY (Priority Order):
1. Character names spoken in dialogue (first names, last names, nicknames, aliases)
   - Full names AND the forms characters actually use: "Cobb", "Mr. Charles"
   - Prioritize names that sound like common words or might be misheard
   - Example: "Cobb" (might be heard as "cop"), "Ariadne", "Saito"
2. Proper nouns spoken aloud: place names, company names, fictional locations
   - Example: "Mombasa", "Limbo", "Proclus Global"
3. Movie-specific vocabulary that characters use in dialogue
   - Invented words, jargon, or technical terms from the movie's world
   - Example: "totem", "extraction", "kick"
4. Catchphrases, recurring spoken phrases, or proper-noun phrases
   - Example: "dream within a dream", "inception"

CRITICAL FORMATTING RULES:
- Proper nouns (names, places, titles): Use appropriate capitalization
  Examples: "Dom Cobb", "Ariadne", "Proclus Global"
- Common nouns and technical terms: Use lowercase
  Examples: "totem", "extraction", "kick"
- Multi-word phrases: Maintain natural capitalization
  Examples: "Mr. Charles", "dream within a dream"

WHAT TO AVOID:
- Common English words the speech engine already handles well (e.g., "dream", "sleep", "target", "architect")
- Thematic or abstract concepts that aren't spoken as specific terms (e.g., "subconscious guilt", "reality vs. dream")
- Behind-the-scenes or production terminology viewers wouldn't hear in dialogue
- Visual elements, props, or set pieces that aren't referred to by name in speech
- Generic genre terms (e.g., "sci-fi", "heist", "thriller")
- Words that Deepgram's base model already transcribes accurately

QUANTITY LIMIT:
Generate at most 50 terms. There is no minimum: a short, certain list beats a padded one. Every term must be:
- Actually spoken by characters or narrators in the movie
- Most likely to be misheard, misspelled, or confused with other words
- Proper nouns, unusual names, or movie-specific vocabulary

The 500 token limit means quality over quantity - prioritize terms with highest potential for transcription errors.

OUTPUT FORMAT:
Provide ONLY a simple comma-separated list of keyterms with proper capitalization. Do not include headers, context notes, or explanations.

Example format:
Dom Cobb,Ariadne,Eames,Arthur,Mal,Saito,Yusuf,Fischer,Proclus Global,Mombasa,totem,extraction,inception,limbo,kick,Mr. Charles

Generate the keyterm list now."""


# Response parsing. A keyterm is at most a short phrase; longer comma-separated
# segments, or longer lines without commas, are prose (preambles, disclaimers).
_MAX_TERM_WORDS = 6
_MAX_SINGLE_TERM_WORDS = 5
_MAX_LABEL_WORDS = 5
_MAX_TERM_CHARS = 60

_FENCE_RE = re.compile(r"^[ \t]*```[\w-]*[ \t]*$", re.MULTILINE)
_BULLET_RE = re.compile(r"^(?:[-*•]|\d+[.)])\s+")
# "Characters: ...", "**Characters:** ...", "**Places**: ..." (label may be all there is)
_LABEL_RE = re.compile(r"^\*{0,2}([^:,*]{1,40}?)\*{0,2}\s*:\*{0,2}\s*(.*)$")


def _parse_list_line(line: str) -> Optional[List[str]]:
    """Split one response line into keyterms.

    Returns [] for lines that carry no terms (blank, header, bare label) and
    None for prose, which the caller treats as a boundary between lists.
    """
    text = line.strip()
    if not text or text.startswith("#"):
        return []
    text = _BULLET_RE.sub("", text)
    label = _LABEL_RE.match(text)
    if label and len(label.group(1).split()) <= _MAX_LABEL_WORDS:
        text = label.group(2).strip()
        if not text:
            return []

    segments = [s.strip().strip("\"'*`").strip() for s in text.split(",")]
    if len(segments) == 1:
        words = len(segments[0].split())
        if words > _MAX_SINGLE_TERM_WORDS or (words >= 3 and segments[0].endswith(".")):
            return None
    else:
        # One over-long name must not cost the whole list: drop it. Prose is
        # mostly long segments, so more than 1 in 5 marks the line as prose.
        short = [s for s in segments if len(s.split()) <= _MAX_TERM_WORDS]
        if (len(segments) - len(short)) * 5 > len(segments):
            return None
        segments = short
    return [s for s in segments if s and len(s) <= _MAX_TERM_CHARS]


class KeytermSearcher:
    """Generate contextually relevant keyterms using LLM analysis."""

    def __init__(
        self,
        provider: LLMProvider,
        model: Any,
        api_key: Optional[str],
        base_url: Optional[str] = None,
    ):
        """
        Initialize KeytermSearcher with LLM configuration.

        Args:
            provider: LLM provider (Anthropic, OpenAI, Google, or Ollama)
            model: ``LLMModel`` for cloud providers (must belong to ``provider``),
                or a free-text model name for Ollama
            api_key: API key for the provider (ignored by Ollama)
            base_url: Ollama endpoint (``http://host:11434/v1``)

        Raises:
            ValueError: If provider/model combination is invalid
        """
        self.provider = provider
        self.model = model  # kept for cost lookup (enum -> pricing; str -> $0)
        self.model_id = model.value if isinstance(model, LLMModel) else model
        self.api_key = api_key
        self.base_url = base_url
        self._client = None

        if provider == LLMProvider.OLLAMA:
            if not isinstance(model, str) or not model.strip():
                raise ValueError("Ollama model name required")
            return
        # Validate provider/model combination against the model catalog
        spec = MODEL_SPECS.get(model)
        if spec is None or spec.provider != provider:
            raise ValueError(f"Model {model} not valid for provider {provider}")

    def generate_from_metadata(
        self,
        metadata: MediaMetadata,
        existing_keyterms: Optional[List[str]] = None,
        preserve_existing: bool = False,
    ) -> Dict[str, Any]:
        """
        Generate keyterms from show/movie metadata using LLM.

        Args:
            metadata: MediaMetadata object with show/movie information
            existing_keyterms: Optional list of existing keyterms
            preserve_existing: If True, merge with existing; if False, overwrite

        Returns:
            Dict containing:
                - keyterms: List[str] - Generated keyterms
                - token_count: int - Total tokens used
                - estimated_cost: float - Cost in USD
                - provider: str - LLM provider used
                - model: str - Model used

        Raises:
            Exception: If LLM API call fails
        """
        # Build prompt
        prompt = self._build_prompt(metadata, existing_keyterms, preserve_existing)

        # Call the LLM via the shared provider layer. The 500-token answer budget
        # matches Deepgram's 500-token keyterm limit; call_llm adds each model's
        # thinking headroom on top.
        max_tokens = 500
        response_text, input_tokens, output_tokens = call_llm(
            self.provider,
            self.model_id,
            self.api_key,
            prompt,
            max_tokens=max_tokens,
            system_prompt=KEYTERM_SYSTEM_PROMPT,
            base_url=self.base_url,
        )

        # Parse response into keyterms
        keyterms = self._parse_response(response_text)

        # If preserving existing, the user's own terms come first and are never dropped:
        # new ones only fill what is left of Deepgram's token limit.
        own = list(existing_keyterms or []) if preserve_existing else []
        own_lower = {k.lower() for k in own}
        new = [k for k in keyterms if k.lower() not in own_lower]
        budget = KEYTERM_TOKEN_LIMIT - sum(estimate_keyterm_tokens(k) for k in own)
        keyterms = own + fit_keyterms(new, budget)

        # Calculate cost using actual token counts from API response
        token_count = input_tokens + output_tokens
        cost = self._calculate_cost(input_tokens, output_tokens)

        return {
            "keyterms": keyterms,
            "token_count": token_count,
            "estimated_cost": cost,
            "provider": self.provider.value,
            "model": self.model_id,
        }

    def estimate_cost(self, metadata: MediaMetadata) -> Dict[str, Any]:
        """
        Estimate cost before making LLM request.

        Args:
            metadata: MediaMetadata object with show/movie information

        Returns:
            Dict containing:
                - estimated_tokens: int - Estimated tokens
                - estimated_cost: float - Estimated cost in USD
                - model: str - Model that will be used
        """
        # Build prompt to estimate token count
        prompt = self._build_prompt(metadata)

        # Rough token estimation: ~1 token per 4 characters
        input_tokens = len(prompt) // 4

        # Estimated response tokens (up to 50 keyterms, ~200 tokens)
        output_tokens = 200

        cost = self._calculate_cost(input_tokens, output_tokens)

        return {
            "estimated_tokens": input_tokens + output_tokens,
            "estimated_cost": cost,
            "model": self.model_id,
        }

    def _build_prompt(
        self,
        metadata: MediaMetadata,
        existing_keyterms: Optional[List[str]] = None,
        preserve_existing: bool = False,
    ) -> str:
        """
        Build the LLM prompt from template and context.

        Args:
            metadata: MediaMetadata object with show/movie information
            existing_keyterms: Optional list of existing keyterms
            preserve_existing: If True, instruct to preserve; if False, use as reference

        Returns:
            Complete prompt string
        """
        # Build existing keyterms section
        existing_section = self._build_existing_keyterms_section(
            existing_keyterms, preserve_existing
        )

        # Format media info for prompt
        media_info = format_metadata_for_prompt(metadata)

        # Choose appropriate template based on media type
        if metadata.media_type == "tv":
            template = KEYTERM_PROMPT_TV_TEMPLATE
        else:
            template = KEYTERM_PROMPT_MOVIE_TEMPLATE

        # Format the template
        prompt = template.format(media_info=media_info, existing_keyterms_section=existing_section)

        return prompt

    def _build_existing_keyterms_section(
        self, existing: Optional[List[str]] = None, preserve: bool = False
    ) -> str:
        """
        Build section for existing keyterms in prompt.

        Args:
            existing: Optional list of existing keyterms
            preserve: If True, instruct to preserve; if False, use as reference

        Returns:
            Formatted section string or empty string
        """
        if not existing:
            return ""

        keyterms_list = ", ".join(existing)

        if preserve:
            return f"""EXISTING KEYTERMS TO PRESERVE:
The following keyterms are already defined and should be included in your response:
{keyterms_list}

Your task is to ADD NEW keyterms that complement these existing ones. Include all existing keyterms in your output."""
        else:
            return f"""REFERENCE KEYTERMS:
The following keyterms were previously used (for reference only):
{keyterms_list}

Feel free to use these as inspiration but generate a fresh, optimized list."""

    def _parse_response(self, response: str) -> List[str]:
        """
        Parse LLM response into list of keyterms.

        Models don't always answer with a bare list. For obscure titles some
        hedge: a list, a disclaimer paragraph, then a revised list. Others add
        a preamble, label their groups ("Characters: ..."), or use bullets.
        Each line is classified as a list line or prose; prose lines split
        the reply into blocks. A later block that mostly repeats the terms so
        far is a revision and replaces them; otherwise blocks are merged.

        Args:
            response: Raw LLM response text

        Returns:
            List of parsed keyterms
        """
        blocks: List[List[str]] = [[]]
        for line in _FENCE_RE.sub("", response).split("\n"):
            terms = _parse_list_line(line)
            if terms is None:
                if blocks[-1]:
                    blocks.append([])
                continue
            blocks[-1].extend(terms)

        keyterms: List[str] = []
        for block in blocks:
            if not block:
                continue
            kept = {t.lower() for t in keyterms}
            repeated = sum(1 for t in block if t.lower() in kept)
            if keyterms and repeated * 2 >= len(block):
                keyterms = []
            keyterms.extend(block)

        # Filter out duplicate terms (case-insensitive), keeping first spelling
        seen = set()
        unique_keyterms = []
        for term in keyterms:
            if term.lower() not in seen:
                seen.add(term.lower())
                unique_keyterms.append(term)

        return unique_keyterms

    def _calculate_cost(self, input_tokens: int, output_tokens: int) -> float:
        """Calculate USD cost for this searcher's model via the shared pricing table."""
        return calculate_cost(self.model, input_tokens, output_tokens)
