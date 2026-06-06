"""Feature importance analysis: MDI, MDA (permutation), and SFI."""
from __future__ import annotations

import numpy as np
import pandas as pd
import structlog

log = structlog.get_logger(__name__)


class FeatureImportanceAnalyser:
    """Runs MDI, MDA, and SFI feature importance methods.

    Designed for tree-based models (LightGBM, XGBoost) but MDA/SFI work
    with any sklearn-compatible estimator.
    """

    def mdi(self, model, feature_names: list[str]) -> dict[str, float]:
        """Mean Decrease Impurity from tree splits.

        This is the built-in ``feature_importances_`` from tree models.
        Fast but biased toward high-cardinality / continuous features.
        """
        if hasattr(model, "feature_importances_"):
            importances = model.feature_importances_
        elif hasattr(model, "models"):
            # EnsembleModel: average across sub-models
            all_imp = []
            for m in model.models:
                if hasattr(m, "feature_importances_"):
                    all_imp.append(m.feature_importances_)
            if not all_imp:
                return {name: 0.0 for name in feature_names}
            importances = np.mean(all_imp, axis=0)
        else:
            log.warning("mdi_no_feature_importances", model_type=type(model).__name__)
            return {name: 0.0 for name in feature_names}

        result = {}
        for name, imp in zip(feature_names, importances):
            result[name] = float(imp)

        # Normalise to sum to 1
        total = sum(result.values())
        if total > 0:
            result = {k: v / total for k, v in result.items()}

        return dict(sorted(result.items(), key=lambda x: -x[1]))

    def mda(
        self,
        model,
        X_test: pd.DataFrame | np.ndarray,
        y_test: pd.Series | np.ndarray,
        feature_names: list[str],
        n_repeats: int = 10,
        scoring: str = "accuracy",
    ) -> dict[str, float]:
        """Mean Decrease Accuracy via permutation importance.

        Shuffles each feature column independently and measures the drop
        in accuracy. More reliable than MDI but slower.

        Uses purged shuffling: when shuffling a feature, we draw from the
        full test set to break any temporal structure.
        """
        from sklearn.metrics import accuracy_score, f1_score

        X_arr = np.asarray(X_test)
        y_arr = np.asarray(y_test)

        # Baseline score
        if hasattr(model, "predict_proba"):
            base_preds = np.argmax(model.predict_proba(X_test), axis=1)
        else:
            base_preds = model.predict(X_test)

        if scoring == "accuracy":
            base_score = accuracy_score(y_arr, base_preds)
        else:
            base_score = f1_score(y_arr, base_preds, average="weighted", zero_division=0)

        result = {}
        rng = np.random.RandomState(42)

        for feat_idx, feat_name in enumerate(feature_names):
            drops = []
            for _ in range(n_repeats):
                X_perm = X_arr.copy()
                # Permute the feature column (breaks temporal dependence)
                X_perm[:, feat_idx] = rng.permutation(X_perm[:, feat_idx])

                if isinstance(X_test, pd.DataFrame):
                    X_perm_df = pd.DataFrame(X_perm, columns=feature_names)
                    perm_input = X_perm_df
                else:
                    perm_input = X_perm

                if hasattr(model, "predict_proba"):
                    perm_preds = np.argmax(model.predict_proba(perm_input), axis=1)
                else:
                    perm_preds = model.predict(perm_input)

                if scoring == "accuracy":
                    perm_score = accuracy_score(y_arr, perm_preds)
                else:
                    perm_score = f1_score(y_arr, perm_preds, average="weighted", zero_division=0)

                drops.append(base_score - perm_score)

            result[feat_name] = float(np.mean(drops))

        return dict(sorted(result.items(), key=lambda x: -x[1]))

    def sfi(
        self,
        X: pd.DataFrame,
        y: pd.Series | np.ndarray,
        feature_names: list[str],
        model_type: str = "lightgbm",
    ) -> dict[str, float]:
        """Single Feature Importance -- train a model on each feature independently.

        Returns the accuracy achieved by each single feature. Features that
        individually have high accuracy are strong standalone predictors.
        """
        from sklearn.model_selection import train_test_split
        from sklearn.metrics import accuracy_score

        y_arr = np.asarray(y)

        X_tr, X_val, y_tr, y_val = train_test_split(
            X, y_arr, test_size=0.2, shuffle=False
        )

        result = {}

        for feat_name in feature_names:
            try:
                X_single_tr = X_tr[[feat_name]] if isinstance(X_tr, pd.DataFrame) else X_tr[:, [feature_names.index(feat_name)]]
                X_single_val = X_val[[feat_name]] if isinstance(X_val, pd.DataFrame) else X_val[:, [feature_names.index(feat_name)]]

                if model_type == "lightgbm":
                    import lightgbm as lgb
                    clf = lgb.LGBMClassifier(
                        num_leaves=15, max_depth=3, n_estimators=50,
                        min_child_samples=30, verbose=-1, random_state=42,
                    )
                else:
                    import xgboost as xgb
                    clf = xgb.XGBClassifier(
                        max_depth=3, n_estimators=50,
                        min_child_weight=30, verbosity=0, random_state=42,
                    )

                clf.fit(X_single_tr, y_tr)
                preds = clf.predict(X_single_val)
                acc = accuracy_score(y_val, preds)
                result[feat_name] = float(acc)

            except Exception as e:
                log.warning("sfi_feature_error", feature=feat_name, error=str(e))
                result[feat_name] = 0.0

        return dict(sorted(result.items(), key=lambda x: -x[1]))

    def full_analysis(
        self,
        model,
        X_train: pd.DataFrame,
        y_train: pd.Series | np.ndarray,
        X_test: pd.DataFrame,
        y_test: pd.Series | np.ndarray,
    ) -> dict:
        """Run all three importance methods and return a combined report.

        Returns
        -------
        dict with keys: "mdi", "mda", "sfi", "top_features", "summary"
        """
        feature_names = list(X_train.columns)

        log.info("feature_importance_start", n_features=len(feature_names))

        # MDI
        mdi_result = self.mdi(model, feature_names)
        log.info("mdi_complete", top3=list(mdi_result.items())[:3])

        # MDA (permutation importance on test set)
        # Map labels for consistency
        from ml.trainer import MLTrainer
        y_test_mapped = MLTrainer._map_labels(y_test)
        mda_result = self.mda(model, X_test, y_test_mapped, feature_names, n_repeats=5)
        log.info("mda_complete", top3=list(mda_result.items())[:3])

        # SFI (single feature importance on train set)
        y_train_mapped = MLTrainer._map_labels(y_train)
        sfi_result = self.sfi(X_train, y_train_mapped, feature_names)
        log.info("sfi_complete", top3=list(sfi_result.items())[:3])

        # Combine: rank features by average rank across all three methods
        ranks = {}
        for method_result in [mdi_result, mda_result, sfi_result]:
            sorted_feats = sorted(method_result.items(), key=lambda x: -x[1])
            for rank, (feat, _) in enumerate(sorted_feats):
                if feat not in ranks:
                    ranks[feat] = []
                ranks[feat].append(rank)

        avg_ranks = {feat: np.mean(r) for feat, r in ranks.items()}
        top_features = sorted(avg_ranks.items(), key=lambda x: x[1])[:10]
        top_feature_names = [f[0] for f in top_features]

        summary = {
            "mdi": mdi_result,
            "mda": mda_result,
            "sfi": sfi_result,
            "top_features": top_feature_names,
            "avg_ranks": dict(sorted(avg_ranks.items(), key=lambda x: x[1])),
        }

        log.info(
            "feature_importance_complete",
            top_10=top_feature_names,
        )

        return summary
