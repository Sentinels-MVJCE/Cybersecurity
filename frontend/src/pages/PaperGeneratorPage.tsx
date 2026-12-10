import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ApiError, fetchPapers, generatePaper } from "../api/client";
import type { PaperSummary } from "../api/types";

export function PaperGeneratorPage() {
  const navigate = useNavigate();
  const [seedInput, setSeedInput] = useState("");
  const [papers, setPapers] = useState<PaperSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadPapers = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await fetchPapers();
      setPapers(list);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load papers");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadPapers();
  }, [loadPapers]);

  const handleGenerate = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setGenerating(true);

    try {
      const trimmed = seedInput.trim();
      let parsedSeed: number | undefined;
      if (trimmed !== "") {
        const num = Number(trimmed);
        if (!Number.isInteger(num) || num < 0) {
          setError("Seed must be a non-negative integer");
          setGenerating(false);
          return;
        }
        parsedSeed = num;
      }
      const created = await generatePaper(parsedSeed);
      navigate(`/admin/papers/${created.id}`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to generate paper");
    } finally {
      setGenerating(false);
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">Paper Generator</h2>
          <p className="page-subtitle">
            Generate reproducible 10-question examination papers (5 APPROVED questions per topic) with SHA-256 canonical manifests.
          </p>
        </div>
      </div>

      {error && (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      )}

      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Generate Examination Paper</h3>
        </div>
        <form className="filter-bar" onSubmit={(e) => void handleGenerate(e)}>
          <div className="field" style={{ minWidth: 260 }}>
            <label htmlFor="random_seed">
              Random Seed (optional, recorded for reproducibility)
            </label>
            <input
              id="random_seed"
              type="number"
              min={0}
              max={2147483647}
              className="input"
              placeholder="Leave blank for random seed"
              value={seedInput}
              onChange={(e) => setSeedInput(e.target.value)}
            />
          </div>
          <button
            type="submit"
            className="btn btn-primary"
            disabled={generating}
          >
            {generating ? "Generating..." : "Generate Paper"}
          </button>
        </form>
      </div>

      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Generated Papers</h3>
        </div>
        {loading ? (
          <p>Loading generated papers...</p>
        ) : papers.length === 0 ? (
          <p>No papers have been generated yet.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Paper ID</th>
                  <th>Questions</th>
                  <th>Seed</th>
                  <th>Created By</th>
                  <th>Created At (UTC)</th>
                  <th>SHA-256 Fingerprint</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {papers.map((p) => (
                  <tr key={p.id}>
                    <td className="mono">#{p.id}</td>
                    <td>{p.question_count}</td>
                    <td className="mono">{p.random_seed}</td>
                    <td>{p.creator_username}</td>
                    <td className="mono">{p.created_at}</td>
                    <td className="mono">{p.fingerprint_sha256}</td>
                    <td>
                      <Link
                        to={`/admin/papers/${p.id}`}
                        className="btn btn-sm btn-primary"
                      >
                        View & Verify
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
