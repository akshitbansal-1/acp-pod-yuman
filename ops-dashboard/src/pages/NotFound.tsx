import { Link } from "react-router";
import { Empty } from "../components/ui";
import { NOT_FOUND } from "../eggs/eggs";

export function NotFound() {
  return (
    <>
      <h1>Not found</h1>
      <Empty plain="This page does not exist." egg={NOT_FOUND} />
      <Link to="/">Back to overview</Link>
    </>
  );
}
