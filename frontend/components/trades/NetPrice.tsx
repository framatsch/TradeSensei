/*
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU Affero General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU Affero General Public License for more details.
 *
 * You should have received a copy of the GNU Affero General Public License
 * along with this program.  If not, see <https://www.gnu.org/licenses/>.
 */

/**
 * NetPrice — net price per spread, marked as credit ("Cr") or debit ("Db").
 * The colour stays neutral: next to the P&L a green credit would look like a profit.
 */

interface Props {
  /** Signed price: positive is a credit, negative a debit. */
  value: string | null | undefined;
}

const MAX_DECIMALS = 4;

export function NetPrice({ value }: Props) {
  if (value === null || value === undefined) return <>—</>;
  const price = Number(Number(value).toFixed(MAX_DECIMALS));
  const amount = `$${Math.abs(price).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: MAX_DECIMALS,
  })}`;
  const [mark, word] = price > 0 ? ["Cr", "credit"] : ["Db", "debit"];

  return (
    <span className="whitespace-nowrap font-mono tabular-nums">
      {amount}
      {price !== 0 && (
        <>
          {" "}
          <span aria-hidden="true">{mark}</span>
          <span className="sr-only">{word}</span>
        </>
      )}
    </span>
  );
}
