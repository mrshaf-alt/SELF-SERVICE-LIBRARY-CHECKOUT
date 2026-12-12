from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
import numpy as np


@dataclass
class MatcherConfig:
    min_embed_score: float = 0.72
    min_margin: float = 0.05
    ocr_conflict_threshold: float = 0.40


class BookMatcher:
    def __init__(
        self,
        catalogue_titles: dict[str, str],          # book_id -> title
        gallery_ids: list[str],
        gallery_embeddings: np.ndarray,           # shape (N, D), L2-normalized
        embed_image_fn: Callable[[Any], np.ndarray],
        barcode_fn: Callable[[Any], str | None],
        ocr_titles_fn: Callable[[Any], list[tuple[str, float]]],  # (book_id, score 0..1)
        config: MatcherConfig = MatcherConfig(),
    ):
        self.catalogue_titles = catalogue_titles
        self.gallery_ids = gallery_ids
        self.gallery_embeddings = gallery_embeddings
        self.embed_image_fn = embed_image_fn
        self.barcode_fn = barcode_fn
        self.ocr_titles_fn = ocr_titles_fn
        self.config = config

    def match(self, image: Any, image_name: str = "") -> dict[str, Any]:
        # 1. Barcode / QR first
        barcode = self.barcode_fn(image)
        if barcode and barcode in self.catalogue_titles:
            return {
                "image_name": image_name,
                "barcode_detected": barcode,
                "embed_top1_id": barcode,
                "embed_top1_score": 1.0,
                "embed_top3_ids": [barcode],
                "ocr_raw_text": "",
                "final_pred_id": barcode,
                "needs_review": False,
                "flag_reason": "",
            }

        # 2. Visual embeddings (primary ranker)
        vec = self.embed_image_fn(image)
        vec = vec / (np.linalg.norm(vec) + 1e-12)
        scores = self.gallery_embeddings @ vec
        order = np.argsort(-scores)[:3]

        top3_ids = [self.gallery_ids[i] for i in order]
        top3_scores = [float(scores[i]) for i in order]
        top1_id = top3_ids[0]
        top1_score = top3_scores[0]
        margin = (top3_scores[0] - top3_scores[1]) if len(top3_scores) > 1 else top1_score

        # 3. OCR second vote (title-only candidates)
        ocr_hits = self.ocr_titles_fn(image)  # sorted best-first: [(book_id, score), ...]
        ocr_top_id, ocr_top_score = ocr_hits[0] if ocr_hits else ("", 0.0)

        final_id = top1_id
        needs_review = False
        reasons = []

        if top1_score < self.config.min_embed_score:
            needs_review = True
            reasons.append("LOW_EMBED_SCORE")
        if margin < self.config.min_margin:
            needs_review = True
            reasons.append("CLOSE_TOP2_MARGIN")
        if ocr_top_id and ocr_top_id != top1_id and ocr_top_score >= self.config.ocr_conflict_threshold:
            if ocr_top_id in top3_ids[1:]:
                final_id = ocr_top_id
                reasons.append("OCR_TIEBREAK_TOP3")
            else:
                needs_review = True
                reasons.append("OCR_EMBED_CONFLICT")

        return {
            "image_name": image_name,
            "barcode_detected": barcode or "",
            "embed_top1_id": top1_id,
            "embed_top1_score": round(top1_score, 4),
            "embed_top3_ids": top3_ids,
            "ocr_raw_text": f"{ocr_top_id}:{ocr_top_score:.2f}" if ocr_top_id else "",
            "final_pred_id": final_id,
            "needs_review": needs_review,
            "flag_reason": "|".join(reasons),
        }


def save_gallery_index(gallery_ids: list[str], out_csv: str | Path) -> None:
    import pandas as pd
    pd.DataFrame({"book_id": gallery_ids}).to_csv(out_csv, index=False)
