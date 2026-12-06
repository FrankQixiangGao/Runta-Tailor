// Shown instead of the message box when Runta has no model provider.
// The API cannot create one, so the user has to do it in the dashboard first.

interface Props {
  dashboardUrl: string;
  onRecheck: () => void;
}

export function ProviderMissing({ dashboardUrl, onRecheck }: Props) {
  return (
    <section className="card">
      <p className="label">Before you start</p>
      <h2>Add a model provider</h2>
      <p>
        Runta needs a model provider (for example an Anthropic API key) before it can run an agent. This can only
        be done in the Runta dashboard.
      </p>
      <p>
        <a href={dashboardUrl} target="_blank" rel="noopener noreferrer">
          Open the Runta dashboard
        </a>
      </p>
      <button type="button" onClick={onRecheck}>
        I added one, check again
      </button>
    </section>
  );
}
