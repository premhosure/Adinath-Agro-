import { useParams } from "react-router-dom";
import LedgerStatementView from "../components/ledgers/LedgerStatementView";

export default function SupplierStatementPage() {
  const { supplierId } = useParams();
  return <LedgerStatementView mode="supplier" partyId={supplierId} />;
}
