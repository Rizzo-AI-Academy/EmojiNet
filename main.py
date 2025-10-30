from datapizza.clients.openai import OpenAIClient
import os
from dotenv import load_dotenv
import pandas as pd
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading
import argparse
import time
from typing import Dict

"""
Parallelized emoji generation script.

Key changes:
- Uses ThreadPoolExecutor to parallelize API calls (I/O bound) for speed.
- Thread-local OpenAI client to avoid cross-thread issues.
- Retries with exponential backoff for transient errors/rate limits.
- Configurable via CLI args or environment variables.

Usage:
  python main.py --input dataset.csv --output dataset_with_emojis.csv --workers 10 --retries 5 --backoff 1.0 --column Frase

Environment variables (alternatives to CLI):
  OPENAI_API_KEY   (required)
  INPUT_CSV        (default: dataset.csv)
  OUTPUT_CSV       (default: dataset_with_emojis.csv)
  MAX_WORKERS      (default: 10)
  MAX_RETRIES      (default: 5)
  INITIAL_BACKOFF  (default: 1.0)
  TEXT_COLUMN      (default: Frase)
"""

# Load environment variables
load_dotenv()

# Thread-local storage for API client
_thread_local = threading.local()


def get_client() -> OpenAIClient:
    if not hasattr(_thread_local, "client"):
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is not set in environment or .env")
        _thread_local.client = OpenAIClient(api_key=api_key)
    return _thread_local.client


def generate_emoji_output(text: str, max_retries: int = 5, initial_backoff: float = 1.0) -> str:
    if not isinstance(text, str) or not text.strip():
        return ""
    backoff = initial_backoff
    for attempt in range(max_retries):
        try:
            client = get_client()
            result = client.invoke(
                f"Translate the following text into a creative combination of 3-5 emojis: '{text}'"
            )
            # result may have .text attribute per datapizza client
            return getattr(result, "text", str(result))
        except Exception as e:
            if attempt == max_retries - 1:
                print(f"[ERROR] Failed after {max_retries} attempts: {e}")
                return ""
            time.sleep(backoff)
            backoff *= 2


def process_dataframe(df: pd.DataFrame, workers: int, retries: int, backoff: float, text_column: str) -> pd.DataFrame:
    if text_column not in df.columns:
        raise KeyError(f"Column '{text_column}' not found in CSV. Available columns: {list(df.columns)}")

    total = len(df)
    if total == 0:
        df["emoji_output"] = []
        return df

    results: Dict[int, str] = {}

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(generate_emoji_output, text, retries, backoff): idx
            for idx, text in df[text_column].items()
        }

        for i, future in enumerate(as_completed(futures), start=1):
            idx = futures[future]
            try:
                out = future.result()
            except Exception as e:
                print(f"[WARN] Row {idx} failed with error: {e}")
                out = ""
            results[idx] = out
            if i % 10 == 0 or i == total:
                print(f"Processed {i}/{total}")

    # Preserve original order when assigning results
    df["emoji_output"] = df.index.map(lambda ix: results.get(ix, ""))
    return df


def main():
    parser = argparse.ArgumentParser(description="Parallel emoji generation for a CSV dataset.")
    parser.add_argument("--input", "-i", default=os.environ.get("INPUT_CSV", "dataset.csv"),
                        help="Path to input CSV (default: dataset.csv or $INPUT_CSV)")
    parser.add_argument("--output", "-o", default=os.environ.get("OUTPUT_CSV", "dataset_with_emojis.csv"),
                        help="Path to output CSV (default: dataset_with_emojis.csv or $OUTPUT_CSV)")
    parser.add_argument("--workers", "-w", type=int, default=int(os.environ.get("MAX_WORKERS", "10")),
                        help="Number of parallel workers (default: 10 or $MAX_WORKERS)")
    parser.add_argument("--retries", type=int, default=int(os.environ.get("MAX_RETRIES", "5")),
                        help="Max retries per request (default: 5 or $MAX_RETRIES)")
    parser.add_argument("--backoff", type=float, default=float(os.environ.get("INITIAL_BACKOFF", "1.0")),
                        help="Initial backoff seconds (default: 1.0 or $INITIAL_BACKOFF)")
    parser.add_argument("--column", "-c", default=os.environ.get("TEXT_COLUMN", "Frase"),
                        help="Name of the text column to process (default: 'Frase' or $TEXT_COLUMN)")
    args = parser.parse_args()

    print(f"Reading: {args.input}")
    df = pd.read_csv(args.input)

    print(f"Processing column '{args.column}' with {args.workers} workers...")
    df = process_dataframe(df, workers=args.workers, retries=args.retries, backoff=args.backoff, text_column=args.column)

    print(f"Writing: {args.output}")
    df.to_csv(args.output, index=False)
    print("Done.")


if __name__ == "__main__":
    main()
