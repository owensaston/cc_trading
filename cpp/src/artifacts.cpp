#include "quant/core/artifacts.hpp"

#include <arrow/api.h>
#include <arrow/io/api.h>
#include <parquet/arrow/writer.h>
#include <parquet/file_reader.h>
#include <parquet/properties.h>

#include <chrono>
#include <memory>
#include <utility>

namespace quant::core {
namespace {

void check(const arrow::Status& status, const std::string& operation) {
    if (!status.ok()) {
        throw DomainError(
            "ARTIFACT_WRITE_FAILED", "An experiment Parquet artifact could not be written.",
            false, {{"operation", operation}, {"arrow_status", status.ToString()}}
        );
    }
}

template <typename Builder>
std::shared_ptr<arrow::Array> finish(Builder& builder) {
    std::shared_ptr<arrow::Array> result;
    check(builder.Finish(&result), "finish_array");
    return result;
}

std::int32_t date32(TradingDate value) {
    using namespace std::chrono;
    const auto year_value = value / 10'000;
    const auto month_value = static_cast<unsigned>((value / 100) % 100);
    const auto day_value = static_cast<unsigned>(value % 100);
    const year_month_day calendar{
        year{year_value}, month{month_value}, day{day_value}
    };
    if (!calendar.ok()) {
        throw DomainError("INVALID_DATE", "Artifact contains an invalid trading date.");
    }
    return static_cast<std::int32_t>((sys_days{calendar} - sys_days{}).count());
}

std::shared_ptr<arrow::DataType> money_type() { return arrow::decimal128(20, 4); }
std::shared_ptr<arrow::DataType> rate_type() { return arrow::decimal128(24, 10); }

void write_table(const std::filesystem::path& path, const std::shared_ptr<arrow::Table>& table) {
    const auto output_result = arrow::io::FileOutputStream::Open(path.string());
    if (!output_result.ok()) {
        check(output_result.status(), "open_output");
    }
    const auto properties = parquet::WriterProperties::Builder()
        .compression(parquet::Compression::ZSTD)
        ->build();
    check(
        parquet::arrow::WriteTable(
            *table, arrow::default_memory_pool(), *output_result, 65'536, properties
        ),
        "write_table"
    );
    check((*output_result)->Close(), "close_output");
}

ArtifactFile write_daily_accounts(
    const std::filesystem::path& directory, const BacktestResult& result
) {
    arrow::Date32Builder dates;
    arrow::Decimal128Builder cash(money_type(), arrow::default_memory_pool());
    arrow::Decimal128Builder market_value(money_type(), arrow::default_memory_pool());
    arrow::Decimal128Builder total_equity(money_type(), arrow::default_memory_pool());
    for (const auto& account : result.daily_accounts) {
        check(dates.Append(date32(account.trade_date)), "append_account_date");
        check(cash.Append(arrow::Decimal128(account.cash.raw())), "append_cash");
        check(market_value.Append(arrow::Decimal128(account.market_value.raw())), "append_market");
        check(total_equity.Append(arrow::Decimal128(account.total_equity.raw())), "append_equity");
    }
    const auto table = arrow::Table::Make(
        arrow::schema({
            arrow::field("trade_date", arrow::date32(), false),
            arrow::field("cash", money_type(), false),
            arrow::field("market_value", money_type(), false),
            arrow::field("total_equity", money_type(), false),
        }),
        {finish(dates), finish(cash), finish(market_value), finish(total_equity)}
    );
    write_table(directory / "daily_assets.parquet", table);
    return {"daily_assets.parquet", table->num_rows()};
}

ArtifactFile write_positions(const std::filesystem::path& directory, const BacktestResult& result) {
    arrow::Date32Builder dates;
    arrow::StringBuilder instruments;
    arrow::Int64Builder total;
    arrow::Int64Builder sellable;
    arrow::Int64Builder acquired_today;
    for (const auto& account : result.daily_accounts) {
        for (const auto& [instrument, position] : account.positions) {
            check(dates.Append(date32(account.trade_date)), "append_position_date");
            check(instruments.Append(instrument), "append_position_instrument");
            check(total.Append(position.total), "append_position_total");
            check(sellable.Append(position.sellable), "append_position_sellable");
            check(acquired_today.Append(position.acquired_today), "append_position_acquired");
        }
    }
    const auto table = arrow::Table::Make(
        arrow::schema({
            arrow::field("trade_date", arrow::date32(), false),
            arrow::field("instrument_id", arrow::utf8(), false),
            arrow::field("total", arrow::int64(), false),
            arrow::field("sellable", arrow::int64(), false),
            arrow::field("acquired_today", arrow::int64(), false),
        }),
        {finish(dates), finish(instruments), finish(total), finish(sellable),
         finish(acquired_today)}
    );
    write_table(directory / "positions.parquet", table);
    return {"positions.parquet", table->num_rows()};
}

ArtifactFile write_targets(const std::filesystem::path& directory, const BacktestResult& result) {
    arrow::Date32Builder dates;
    arrow::StringBuilder instruments;
    arrow::Decimal128Builder weights(rate_type(), arrow::default_memory_pool());
    for (const auto& snapshot : result.target_portfolios) {
        for (const auto& position : snapshot.target.positions) {
            check(dates.Append(date32(snapshot.trade_date)), "append_target_date");
            check(instruments.Append(position.instrument_id), "append_target_instrument");
            check(weights.Append(arrow::Decimal128(position.weight.raw())), "append_target_weight");
        }
    }
    const auto table = arrow::Table::Make(
        arrow::schema({
            arrow::field("trade_date", arrow::date32(), false),
            arrow::field("instrument_id", arrow::utf8(), false),
            arrow::field("weight", rate_type(), false),
        }),
        {finish(dates), finish(instruments), finish(weights)}
    );
    write_table(directory / "target_portfolios.parquet", table);
    return {"target_portfolios.parquet", table->num_rows()};
}

std::string side_text(Side side) { return side == Side::buy ? "buy" : "sell"; }

std::string status_text(OrderStatus status) {
    switch (status) {
    case OrderStatus::pending: return "pending";
    case OrderStatus::filled: return "filled";
    case OrderStatus::partially_filled: return "partially_filled";
    case OrderStatus::cancelled: return "cancelled";
    case OrderStatus::rejected: return "rejected";
    }
    throw DomainError("INVALID_ORDER_STATUS", "Order status cannot be serialized.");
}

ArtifactFile write_orders(const std::filesystem::path& directory, const BacktestResult& result) {
    arrow::StringBuilder ids, instruments, sides, statuses, terminal_codes;
    arrow::Int64Builder quantities, filled;
    arrow::Date32Builder dates;
    for (const auto& order : result.orders) {
        check(ids.Append(order.order_id), "append_order_id");
        check(instruments.Append(order.instrument_id), "append_order_instrument");
        check(sides.Append(side_text(order.side)), "append_order_side");
        check(quantities.Append(order.quantity), "append_order_quantity");
        check(filled.Append(order.filled_quantity), "append_order_filled");
        check(dates.Append(date32(order.created_date)), "append_order_date");
        check(statuses.Append(status_text(order.status)), "append_order_status");
        check(
            order.terminal_code ? terminal_codes.Append(*order.terminal_code)
                                : terminal_codes.AppendNull(),
            "append_order_terminal"
        );
    }
    const auto table = arrow::Table::Make(
        arrow::schema({
            arrow::field("order_id", arrow::utf8(), false),
            arrow::field("instrument_id", arrow::utf8(), false),
            arrow::field("side", arrow::utf8(), false),
            arrow::field("quantity", arrow::int64(), false),
            arrow::field("filled_quantity", arrow::int64(), false),
            arrow::field("created_date", arrow::date32(), false),
            arrow::field("status", arrow::utf8(), false),
            arrow::field("terminal_code", arrow::utf8(), true),
        }),
        {finish(ids), finish(instruments), finish(sides), finish(quantities), finish(filled),
         finish(dates), finish(statuses), finish(terminal_codes)}
    );
    write_table(directory / "orders.parquet", table);
    return {"orders.parquet", table->num_rows()};
}

ArtifactFile write_fills(const std::filesystem::path& directory, const BacktestResult& result) {
    arrow::StringBuilder order_ids, instruments, sides;
    arrow::Int64Builder quantities;
    arrow::Decimal128Builder prices(money_type(), arrow::default_memory_pool());
    arrow::Decimal128Builder notionals(money_type(), arrow::default_memory_pool());
    arrow::Decimal128Builder commissions(money_type(), arrow::default_memory_pool());
    arrow::Decimal128Builder stamp_taxes(money_type(), arrow::default_memory_pool());
    arrow::Decimal128Builder transfer_fees(money_type(), arrow::default_memory_pool());
    arrow::Date32Builder dates;
    for (const auto& fill : result.fills) {
        check(order_ids.Append(fill.order_id), "append_fill_order");
        check(instruments.Append(fill.instrument_id), "append_fill_instrument");
        check(sides.Append(side_text(fill.side)), "append_fill_side");
        check(quantities.Append(fill.quantity), "append_fill_quantity");
        check(prices.Append(arrow::Decimal128(fill.price.raw())), "append_fill_price");
        check(notionals.Append(arrow::Decimal128(fill.notional.raw())), "append_fill_notional");
        check(commissions.Append(arrow::Decimal128(fill.commission.raw())), "append_commission");
        check(stamp_taxes.Append(arrow::Decimal128(fill.stamp_tax.raw())), "append_stamp_tax");
        check(transfer_fees.Append(arrow::Decimal128(fill.transfer_fee.raw())), "append_transfer");
        check(dates.Append(date32(fill.trade_date)), "append_fill_date");
    }
    const auto table = arrow::Table::Make(
        arrow::schema({
            arrow::field("order_id", arrow::utf8(), false),
            arrow::field("instrument_id", arrow::utf8(), false),
            arrow::field("side", arrow::utf8(), false),
            arrow::field("quantity", arrow::int64(), false),
            arrow::field("price", money_type(), false),
            arrow::field("notional", money_type(), false),
            arrow::field("commission", money_type(), false),
            arrow::field("stamp_tax", money_type(), false),
            arrow::field("transfer_fee", money_type(), false),
            arrow::field("trade_date", arrow::date32(), false),
        }),
        {finish(order_ids), finish(instruments), finish(sides), finish(quantities),
         finish(prices), finish(notionals), finish(commissions), finish(stamp_taxes),
         finish(transfer_fees), finish(dates)}
    );
    write_table(directory / "fills.parquet", table);
    return {"fills.parquet", table->num_rows()};
}

ArtifactFile write_rejections(const std::filesystem::path& directory, const BacktestResult& result) {
    arrow::StringBuilder order_ids, codes;
    arrow::Date32Builder dates;
    for (const auto& rejection : result.rejections) {
        check(order_ids.Append(rejection.order_id), "append_rejection_order");
        check(codes.Append(rejection.code), "append_rejection_code");
        check(dates.Append(date32(rejection.trade_date)), "append_rejection_date");
    }
    const auto table = arrow::Table::Make(
        arrow::schema({
            arrow::field("order_id", arrow::utf8(), false),
            arrow::field("code", arrow::utf8(), false),
            arrow::field("trade_date", arrow::date32(), false),
        }),
        {finish(order_ids), finish(codes), finish(dates)}
    );
    write_table(directory / "rejections.parquet", table);
    return {"rejections.parquet", table->num_rows()};
}

ArtifactFile write_ledger(const std::filesystem::path& directory, const BacktestResult& result) {
    arrow::StringBuilder ids, instruments, codes;
    arrow::Date32Builder dates;
    arrow::Decimal128Builder cash_delta(money_type(), arrow::default_memory_pool());
    arrow::Int64Builder quantity_delta;
    for (const auto& entry : result.ledger_entries) {
        check(ids.Append(entry.entry_id), "append_ledger_id");
        check(
            entry.trade_date == 0 ? dates.AppendNull() : dates.Append(date32(entry.trade_date)),
            "append_ledger_date"
        );
        check(instruments.Append(entry.instrument_id), "append_ledger_instrument");
        check(codes.Append(entry.code), "append_ledger_code");
        check(cash_delta.Append(arrow::Decimal128(entry.cash_delta.raw())), "append_cash_delta");
        check(quantity_delta.Append(entry.quantity_delta), "append_quantity_delta");
    }
    const auto table = arrow::Table::Make(
        arrow::schema({
            arrow::field("entry_id", arrow::utf8(), false),
            arrow::field("trade_date", arrow::date32(), true),
            arrow::field("instrument_id", arrow::utf8(), false),
            arrow::field("code", arrow::utf8(), false),
            arrow::field("cash_delta", money_type(), false),
            arrow::field("quantity_delta", arrow::int64(), false),
        }),
        {finish(ids), finish(dates), finish(instruments), finish(codes), finish(cash_delta),
         finish(quantity_delta)}
    );
    write_table(directory / "ledger.parquet", table);
    return {"ledger.parquet", table->num_rows()};
}

ArtifactFile write_journal(const std::filesystem::path& directory, const BacktestResult& result) {
    arrow::UInt64Builder sequences;
    arrow::Date32Builder dates;
    arrow::StringBuilder codes, references;
    for (const auto& event : result.journal) {
        check(sequences.Append(event.sequence), "append_journal_sequence");
        check(dates.Append(date32(event.trade_date)), "append_journal_date");
        check(codes.Append(event.code), "append_journal_code");
        check(references.Append(event.reference), "append_journal_reference");
    }
    const auto table = arrow::Table::Make(
        arrow::schema({
            arrow::field("sequence", arrow::uint64(), false),
            arrow::field("trade_date", arrow::date32(), false),
            arrow::field("code", arrow::utf8(), false),
            arrow::field("reference", arrow::utf8(), false),
        }),
        {finish(sequences), finish(dates), finish(codes), finish(references)}
    );
    write_table(directory / "journal.parquet", table);
    return {"journal.parquet", table->num_rows()};
}

}  // namespace

std::vector<ArtifactFile> write_result_parquet(
    const std::filesystem::path& directory, const BacktestResult& result
) {
    return {
        write_daily_accounts(directory, result), write_positions(directory, result),
        write_targets(directory, result), write_orders(directory, result),
        write_fills(directory, result), write_rejections(directory, result),
        write_ledger(directory, result), write_journal(directory, result),
    };
}

std::int64_t parquet_row_count(const std::filesystem::path& path) {
    try {
        return parquet::ParquetFileReader::OpenFile(path.string(), false)->metadata()->num_rows();
    } catch (const std::exception& error) {
        throw DomainError(
            "PARQUET_READ_FAILED", "Experiment Parquet metadata could not be read.", false,
            {{"parquet_error", error.what()}}
        );
    }
}

}  // namespace quant::core
