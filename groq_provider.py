import os
import groq
from retry import retry_with_backoff

class GroqProvider:
    def __init__(self, api_key: str = None, model: str = "llama-3.3-70b-versatile"):
        self.api_key = api_key or os.environ.get("GROQ_API_KEY")
        if not self.api_key:
            raise ValueError("GROQ_API_KEY must be provided.")
        self.client = groq.Groq(api_key=self.api_key)
        self.model = model

    @retry_with_backoff(retries=3, backoff_in_seconds=1)
    def generate_sql(self, system_prompt: str, user_prompt: str) -> str:
        completion = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            temperature=0,
            max_tokens=1024,
            stream=False,
        )
        return completion.choices[0].message.content.strip()
