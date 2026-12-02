import logging
from transformers import pipeline

logger = logging.getLogger('watcher.threats_watcher')

# Global model cache to prevent redundant loading
_ner_pipeline = None

def get_ner_pipeline():
    """
    Load the NER pipeline (dslim/bert-base-NER): fast entity extraction (PER, ORG, LOC, MISC) on many RSS titles, without an LLM.

    Returns:
        transformers.pipelines.Pipeline: The initialized NER pipeline, or None if loading fails.
    """
    global _ner_pipeline
    if _ner_pipeline is None:
        try:
            _ner_pipeline = pipeline(
                "ner",
                model="dslim/bert-base-NER",
                aggregation_strategy="simple"
            )
            logger.info("NER model (dslim/bert-base-NER) loaded successfully.")
        except Exception as e:
            logger.error(f"Failed to load NER model: {e}")
            return None
    return _ner_pipeline
