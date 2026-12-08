export default function ModulePlaceholderPage({ title }) {
  return (
    <>
      <div className="page-header-row">
        <div>
          <h1 className="page-title">{title}</h1>
          <div className="page-breadcrumb">Adinath Agro Service / {title}</div>
        </div>
      </div>

      <div className="card">
        <div className="card-body">
          <div className="empty-state">
            {title} module will be connected in the next implementation stage.
          </div>
        </div>
      </div>
    </>
  );
}
