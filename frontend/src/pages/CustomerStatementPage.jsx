import { useParams } from "react-router-dom";
import LedgerStatementView from "../components/ledgers/LedgerStatementView";

export default function CustomerStatementPage() {
  const { customerId } = useParams();
  return <LedgerStatementView mode="customer" partyId={customerId} />;
}
