#include "quant/core/engine.hpp"

#include <algorithm>
#include <cmath>
#include <numeric>
#include <set>
#include <tuple>
#include <utility>

namespace quant::core {
namespace {

constexpr auto rate_scale = 10'000'000'000LL;

Rate ratio_to_rate(long double value) {
    const auto raw = std::llround(value * static_cast<long double>(rate_scale));
    return Rate::from_raw(raw);
}

Price slipped_price(Price open, Side side, Rate rate) {
    const auto rate_raw = side == Side::buy ? rate_scale + rate.raw()
                                            : rate_scale - rate.raw();
    try {
        const auto raw = wide::multiply_divide(
            open.raw(), rate_raw, rate_scale, false, side == Side::buy
        ).quotient;
        if (raw < 0) {
            throw std::overflow_error("negative slipped price");
        }
        return Price::from_raw(raw);
    } catch (const std::overflow_error&) {
        throw DomainError("DECIMAL_OVERFLOW", "Slipped execution price overflowed.");
    }
}

Money total_fee(const Fill& fill) {
    return fill.commission + fill.stamp_tax + fill.transfer_fee;
}

std::string next_order_id(std::size_t value) {
    return "order-" + std::to_string(value);
}

const MarketBar* find_bar(const std::vector<MarketBar>& bars, const std::string& id) {
    const auto iterator = std::ranges::find(bars, id, &MarketBar::instrument_id);
    return iterator == bars.end() ? nullptr : &*iterator;
}

}  // namespace

std::span<const Price> StrategyContext::history(
    const std::string& instrument_id, std::optional<TradingDate> requested_date
) const {
    if (requested_date && *requested_date > current_date) {
        throw DomainError("FUTURE_DATA_ACCESS", "Strategy requested data after current close.");
    }
    const auto iterator = adjusted_close_history.find(instrument_id);
    if (iterator == adjusted_close_history.end()) {
        return {};
    }
    return iterator->second;
}

void BasicRiskManager::validate(const TargetPortfolio& target) const {
    std::set<std::string> instruments;
    std::int64_t total = 0;
    for (const auto& position : target.positions) {
        if (!instruments.insert(position.instrument_id).second) {
            throw DomainError("DUPLICATE_TARGET", "Target portfolio contains duplicate instruments.");
        }
        if (position.weight.raw() < 0) {
            throw DomainError("INVALID_TARGET_WEIGHT", "Target weight cannot be negative.");
        }
        if (position.weight.raw() > rate_scale - total) {
            throw DomainError("TARGET_WEIGHT_EXCEEDED", "Target weights exceed 100 percent.");
        }
        total += position.weight.raw();
    }
}

Quantity DailyMatcher::executable_quantity(
    const Order& order, const MarketBar& bar, const std::optional<MarketBar>& previous,
    Rate participation_rate
) const {
    if (bar.status == TradingStatus::suspended) {
        return 0;
    }
    if (bar.status != TradingStatus::trading) {
        throw DomainError("MISSING_TRADING_CONSTRAINT", "Trading status is not tradable.");
    }
    if (bar.upper_limit && bar.lower_limit) {
        if (order.side == Side::buy && bar.open >= *bar.upper_limit) {
            throw DomainError("LIMIT_UP_BUY_REJECTED", "Buy order rejected at upper price limit.");
        }
        if (order.side == Side::sell && bar.open <= *bar.lower_limit) {
            throw DomainError("LIMIT_DOWN_SELL_REJECTED", "Sell order rejected at lower price limit.");
        }
    }
    if (!previous) {
        throw DomainError("MISSING_PREVIOUS_VOLUME", "Previous visible volume is required.");
    }
    const Quantity cap = floor_participation(previous->volume, participation_rate);
    return std::max<Quantity>(0, std::min(order.quantity - order.filled_quantity, cap));
}

AccountLedger::AccountLedger(Money initial_cash)
    : AccountLedger(initial_cash, {}) {}

AccountLedger::AccountLedger(
    Money initial_cash, const std::map<std::string, Position>& initial_positions
) : cash_(initial_cash), positions_(initial_positions) {
    if (initial_cash.raw() < 0) {
        throw DomainError("INVALID_INITIAL_CASH", "Initial cash cannot be negative.");
    }
    for (const auto& [instrument_id, position] : positions_) {
        if (instrument_id.empty() || position.total < 0 || position.sellable < 0
            || position.acquired_today < 0 || position.sellable > position.total
            || position.acquired_today > position.total) {
            throw DomainError("INVALID_INITIAL_POSITION", "Initial position state is invalid.");
        }
    }
    entries_.push_back({"ledger-1", 0, "", "INITIAL_CASH", initial_cash, 0});
}

void AccountLedger::release_t_plus_one() {
    for (auto& [instrument, position] : positions_) {
        static_cast<void>(instrument);
        position.sellable += position.acquired_today;
        position.acquired_today = 0;
    }
}

void AccountLedger::apply(const CorporateAction& action) {
    auto& position = positions_[action.instrument_id];
    Money cash_delta{};
    Quantity quantity_delta = 0;
    if (action.cash_per_share) {
        cash_delta = action.cash_per_share->multiply_integer(position.total);
        cash_ += cash_delta;
    }
    if (action.share_ratio) {
        const auto division = wide::multiply_divide(
            position.total, action.share_ratio->raw(), rate_scale
        );
        if (division.remainder != 0) {
            throw DomainError("NON_INTEGRAL_CORPORATE_ACTION", "Corporate action creates fractional shares.");
        }
        const auto new_total = division.quotient;
        const auto added = new_total - position.total;
        quantity_delta = added;
        position.total = new_total;
        position.sellable += added;
    }
    entries_.push_back({
        "ledger-" + std::to_string(entries_.size() + 1), action.effective_date,
        action.instrument_id, "CORPORATE_ACTION", cash_delta, quantity_delta
    });
}

void AccountLedger::book(const Fill& fill) {
    auto& position = positions_[fill.instrument_id];
    const Money fees = total_fee(fill);
    Money cash_delta{};
    Quantity quantity_delta = 0;
    if (fill.side == Side::buy) {
        const Money debit = fill.notional + fees;
        if (cash_ < debit) {
            throw DomainError("INSUFFICIENT_CASH", "Fill exceeds available cash.");
        }
        cash_ -= debit;
        cash_delta = Money{} - debit;
        quantity_delta = fill.quantity;
        position.total += fill.quantity;
        position.acquired_today += fill.quantity;
    } else {
        if (fill.quantity > position.sellable || fill.quantity > position.total) {
            throw DomainError("INSUFFICIENT_SELLABLE", "Fill exceeds sellable position.");
        }
        cash_delta = fill.notional - fees;
        cash_ += cash_delta;
        quantity_delta = -fill.quantity;
        position.total -= fill.quantity;
        position.sellable -= fill.quantity;
    }
    entries_.push_back({
        "ledger-" + std::to_string(entries_.size() + 1), fill.trade_date,
        fill.instrument_id, fill.side == Side::buy ? "TRADE_BUY" : "TRADE_SELL",
        cash_delta, quantity_delta
    });
}

Money AccountLedger::cash() const { return cash_; }

Position AccountLedger::position(const std::string& instrument_id) const {
    const auto iterator = positions_.find(instrument_id);
    return iterator == positions_.end() ? Position{} : iterator->second;
}

std::span<const LedgerEntry> AccountLedger::entries() const { return entries_; }

AccountSnapshot AccountLedger::mark_to_market(
    TradingDate date, const std::vector<MarketBar>& bars
) const {
    Money market_value{};
    for (const auto& [instrument_id, position] : positions_) {
        if (position.total == 0) {
            continue;
        }
        const auto* bar = find_bar(bars, instrument_id);
        if (bar == nullptr) {
            throw DomainError("MISSING_VALUATION_PRICE", "Position has no closing valuation price.");
        }
        market_value += notional(bar->close, position.total);
    }
    return AccountSnapshot{date, cash_, market_value, cash_ + market_value, positions_};
}

PerformanceMetrics PerformanceAnalyzer::analyze(
    std::span<const AccountSnapshot> accounts, std::span<const Fill> fills,
    std::size_t rejection_count, std::size_t order_count, Money initial_cash
) const {
    PerformanceMetrics result{};
    if (accounts.empty() || initial_cash.raw() <= 0) {
        return result;
    }
    const auto first = static_cast<long double>(initial_cash.raw());
    const auto last = static_cast<long double>(accounts.back().total_equity.raw());
    const long double cumulative = last / first - 1.0L;
    result.cumulative_return = ratio_to_rate(cumulative);
    result.annualized_return = ratio_to_rate(
        std::pow(1.0L + cumulative, 252.0L / accounts.size()) - 1.0L
    );

    long double peak = static_cast<long double>(accounts.front().total_equity.raw());
    long double max_drawdown = 0;
    std::vector<long double> returns;
    for (std::size_t index = 0; index < accounts.size(); ++index) {
        const auto equity = static_cast<long double>(accounts[index].total_equity.raw());
        peak = std::max(peak, equity);
        max_drawdown = std::max(max_drawdown, (peak - equity) / peak);
        if (index > 0) {
            const auto prior = static_cast<long double>(accounts[index - 1].total_equity.raw());
            returns.push_back(equity / prior - 1.0L);
        }
    }
    result.maximum_drawdown = ratio_to_rate(max_drawdown);
    if (!returns.empty()) {
        const auto mean = std::accumulate(returns.begin(), returns.end(), 0.0L) / returns.size();
        long double variance = 0;
        for (const auto value : returns) {
            variance += (value - mean) * (value - mean);
        }
        variance /= returns.size();
        const auto volatility = std::sqrt(variance) * std::sqrt(252.0L);
        result.annualized_volatility = ratio_to_rate(volatility);
        result.sharpe = volatility == 0 ? Rate{} : ratio_to_rate(mean * 252.0L / volatility);
    }
    Money fees{};
    Money traded{};
    for (const auto& fill : fills) {
        fees += total_fee(fill);
        traded += fill.notional;
    }
    result.total_fees = fees;
    result.turnover = ratio_to_rate(
        static_cast<long double>(traded.raw()) / (2.0L * first)
    );
    result.rejection_rate = order_count == 0
        ? Rate{}
        : ratio_to_rate(static_cast<long double>(rejection_count) / order_count);
    return result;
}

SmaTrendStrategy::SmaTrendStrategy(
    std::string instrument_id, std::size_t short_window, std::size_t long_window
) : instrument_id_(std::move(instrument_id)), short_window_(short_window),
    long_window_(long_window) {
    if (short_window == 0 || short_window >= long_window) {
        throw DomainError("INVALID_SMA_WINDOWS", "SMA windows must satisfy 0 < short < long.");
    }
}

TargetPortfolio SmaTrendStrategy::on_after_close(const StrategyContext& context) {
    const auto values = context.history(instrument_id_);
    if (values.size() < long_window_) {
        return {};
    }
    const auto sum = [&](std::size_t window) {
        std::int64_t total = 0;
        for (std::size_t index = values.size() - window; index < values.size(); ++index) {
            try {
                total = wide::checked_add(total, values[index].raw());
            } catch (const std::overflow_error&) {
                throw DomainError("DECIMAL_OVERFLOW", "SMA window sum overflowed.");
            }
        }
        return total;
    };
    const auto short_sum = sum(short_window_);
    const auto long_sum = sum(long_window_);
    if (wide::compare_nonnegative_products(
            short_sum, long_window_, long_sum, short_window_
        ) > 0) {
        return TargetPortfolio{{TargetPosition{instrument_id_, Weight::parse("1.0000000000")}}};
    }
    return {};
}

Money commission_for(Money value, const FeeSchedule& schedule) {
    const auto calculated = apply_rate(value, schedule.commission_rate);
    return std::max(calculated, schedule.minimum_commission);
}

Money stamp_tax_for(
    Money value, AssetType asset_type, Side side, const FeeSchedule& schedule
) {
    return asset_type == AssetType::equity && side == Side::sell
        ? apply_rate(value, schedule.equity_sell_stamp_rate)
        : Money{};
}

Money transfer_fee_for(Money value, AssetType asset_type, const FeeSchedule& schedule) {
    return asset_type == AssetType::equity
        ? apply_rate(value, schedule.equity_transfer_rate)
        : Money{};
}

BacktestApplicationService::BacktestApplicationService(
    IDataPortal& portal, IStrategy& strategy, IRiskManager& risk_manager, IMatcher& matcher,
    IPerformanceAnalyzer& performance
) : BacktestApplicationService(
    portal, strategy, risk_manager, matcher, performance, nullptr
) {}

BacktestApplicationService::BacktestApplicationService(
    IDataPortal& portal, IStrategy& strategy, IRiskManager& risk_manager, IMatcher& matcher,
    IPerformanceAnalyzer& performance, IProgressObserver* progress_observer
) : portal_(portal), strategy_(strategy), risk_manager_(risk_manager), matcher_(matcher),
    performance_(performance), progress_observer_(progress_observer) {}

BacktestResult BacktestApplicationService::run(const BacktestRequest& request) const {
    if (request.request_schema_version != "1.1" || request.data_snapshot_id.empty()
        || request.universe.empty()
        || request.start_date > request.end_date || request.initial_cash.raw() <= 0
        || request.max_participation_rate.raw() <= 0
        || request.max_participation_rate.raw() > rate_scale) {
        throw DomainError("INVALID_BACKTEST_REQUEST", "BacktestRequest 1.1 has invalid core fields.");
    }
    AccountLedger ledger(request.initial_cash, request.initial_positions);
    BacktestResult result{};
    result.experiment_id = "deterministic-pending";
    std::vector<Order> pending;
    std::map<std::string, std::vector<Price>> history;
    std::size_t order_sequence = 0;
    std::uint64_t journal_sequence = 0;
    const auto journal = [&](TradingDate date, std::string code, std::string reference = "") {
        result.journal.push_back({++journal_sequence, date, std::move(code), std::move(reference)});
    };
    const std::set<std::string> universe(request.universe.begin(), request.universe.end());
    if (universe.size() != request.universe.size() || universe.contains("")) {
        throw DomainError("INVALID_BACKTEST_REQUEST", "Universe must be non-empty and unique.");
    }

    const auto trading_dates = portal_.trading_dates(request.start_date, request.end_date);
    if (trading_dates.empty()) {
        throw DomainError("INSUFFICIENT_DATA_COVERAGE", "Backtest window has no trading dates.");
    }
    if (!std::ranges::is_sorted(trading_dates)
        || std::adjacent_find(trading_dates.begin(), trading_dates.end()) != trading_dates.end()) {
        throw DomainError("INVALID_TRADING_CALENDAR", "Trading dates must be unique and sorted.");
    }

    std::size_t completed_days = 0;
    for (const auto date : trading_dates) {
        journal(date, "DAY_STARTED");
        ledger.release_t_plus_one();
        for (const auto& action : portal_.corporate_actions(date)) {
            ledger.apply(action);
            journal(date, "CORPORATE_ACTION", action.instrument_id);
        }
        auto bars = portal_.bars(date);
        std::ranges::sort(pending, [](const Order& left, const Order& right) {
            if (left.side != right.side) {
                return left.side == Side::sell;
            }
            return std::tie(left.instrument_id, left.order_id)
                < std::tie(right.instrument_id, right.order_id);
        });
        std::vector<Order> still_pending;
        for (auto order : pending) {
            const auto* bar = find_bar(bars, order.instrument_id);
            if (bar == nullptr) {
                still_pending.push_back(std::move(order));
                journal(date, "ORDER_PENDING_MISSING_BAR", still_pending.back().order_id);
                continue;
            }
            try {
                const auto previous = portal_.previous_bar(order.instrument_id, date);
                Quantity quantity = matcher_.executable_quantity(
                    order, *bar, previous, request.max_participation_rate
                );
                if (bar->status == TradingStatus::suspended || quantity == 0) {
                    still_pending.push_back(std::move(order));
                    journal(date, "ORDER_PENDING", still_pending.back().order_id);
                    continue;
                }
                if (order.side == Side::sell) {
                    quantity = std::min(quantity, ledger.position(order.instrument_id).sellable);
                } else {
                    quantity = (quantity / request.rules.buy_lot_size)
                        * request.rules.buy_lot_size;
                }
                if (quantity <= 0) {
                    throw DomainError(
                        order.side == Side::buy ? "LIQUIDITY_LIMIT" : "INSUFFICIENT_SELLABLE",
                        order.side == Side::buy ? "No complete lot is executable."
                                                : "No sellable position is available."
                    );
                }
                auto price = slipped_price(
                    bar->open, order.side,
                    order.side == Side::buy ? request.buy_slippage : request.sell_slippage
                );
                auto value = notional(price, quantity);
                auto commission = commission_for(value, request.fees);
                auto stamp = stamp_tax_for(value, bar->asset_type, order.side, request.fees);
                auto transfer = transfer_fee_for(value, bar->asset_type, request.fees);
                if (order.side == Side::buy) {
                    while (quantity >= request.rules.buy_lot_size
                           && ledger.cash() < value + commission + transfer) {
                        quantity -= request.rules.buy_lot_size;
                        value = notional(price, quantity);
                        commission = commission_for(value, request.fees);
                        transfer = transfer_fee_for(value, bar->asset_type, request.fees);
                    }
                    if (quantity <= 0) {
                        throw DomainError("INSUFFICIENT_CASH", "No complete lot is affordable.");
                    }
                }
                Fill fill{order.order_id, order.instrument_id, order.side, quantity, price,
                          value, commission, stamp, transfer, date};
                ledger.book(fill);
                result.fills.push_back(fill);
                journal(date, "FILL", fill.order_id);
                order.filled_quantity += quantity;
                if (order.filled_quantity == order.quantity) {
                    order.status = OrderStatus::filled;
                } else {
                    order.status = OrderStatus::partially_filled;
                    order.terminal_code = "LIQUIDITY_LIMIT";
                    result.rejections.push_back({order.order_id, "LIQUIDITY_LIMIT", date});
                    journal(date, "ORDER_PARTIAL", order.order_id);
                }
                result.orders.push_back(order);
            } catch (const DomainError& error) {
                if (error.code() == "LIMIT_UP_BUY_REJECTED"
                    || error.code() == "LIMIT_DOWN_SELL_REJECTED"
                    || error.code() == "MISSING_TRADING_CONSTRAINT"
                    || error.code() == "MISSING_PREVIOUS_VOLUME"
                    || error.code() == "INSUFFICIENT_CASH"
                    || error.code() == "LIQUIDITY_LIMIT"
                    || error.code() == "INSUFFICIENT_SELLABLE") {
                    order.status = OrderStatus::rejected;
                    order.terminal_code = error.code();
                    result.rejections.push_back({order.order_id, error.code(), date});
                    result.orders.push_back(order);
                    journal(date, "ORDER_REJECTED", order.order_id);
                } else {
                    throw;
                }
            }
        }

        const auto account = ledger.mark_to_market(date, bars);
        result.daily_accounts.push_back(account);
        for (const auto& bar : bars) {
            history[bar.instrument_id].push_back(bar.adjusted_close);
        }
        StrategyContext context{date, account.total_equity, history};
        const auto target = strategy_.on_after_close(context);
        for (const auto& item : target.positions) {
            if (!universe.contains(item.instrument_id)) {
                throw DomainError(
                    "TARGET_OUTSIDE_UNIVERSE", "Strategy targeted an instrument outside the universe."
                );
            }
        }
        risk_manager_.validate(target);
        result.target_portfolios.push_back({date, target});
        journal(date, "TARGET_PORTFOLIO");
        std::map<std::string, Weight> weights;
        for (const auto& item : target.positions) {
            weights[item.instrument_id] = item.weight;
        }
        std::set<std::string> instruments;
        for (const auto& [instrument, position] : account.positions) {
            static_cast<void>(position);
            instruments.insert(instrument);
        }
        for (const auto& [instrument, weight] : weights) {
            static_cast<void>(weight);
            instruments.insert(instrument);
        }
        for (const auto& order : still_pending) {
            instruments.insert(order.instrument_id);
        }
        for (const auto& instrument : instruments) {
            const auto* bar = find_bar(bars, instrument);
            const auto weight = weights.contains(instrument) ? weights.at(instrument) : Weight{};
            Quantity target_quantity = 0;
            if (weight.raw() > 0) {
                if (bar == nullptr) {
                    throw DomainError(
                        "MISSING_TARGET_PRICE", "Target instrument has no current closing price."
                    );
                }
                const auto target_value = account.total_equity.multiply(weight);
                target_quantity = floor_quantity(target_value, bar->close);
                target_quantity = (target_quantity / request.rules.buy_lot_size)
                    * request.rules.buy_lot_size;
            }
            const auto current = ledger.position(instrument).total;
            Quantity pending_delta = 0;
            for (const auto& order : still_pending) {
                if (order.instrument_id == instrument) {
                    pending_delta += order.side == Side::buy
                        ? order.quantity - order.filled_quantity
                        : -(order.quantity - order.filled_quantity);
                }
            }
            const Quantity desired_delta = target_quantity - current;
            if (desired_delta == pending_delta) {
                continue;
            }
            std::erase_if(still_pending, [&](Order& order) {
                if (order.instrument_id != instrument) {
                    return false;
                }
                order.status = OrderStatus::cancelled;
                order.terminal_code = "TARGET_REBALANCED";
                result.orders.push_back(order);
                journal(date, "ORDER_CANCELLED", order.order_id);
                return true;
            });
            if (desired_delta == 0) {
                continue;
            }
            const auto side = desired_delta > 0 ? Side::buy : Side::sell;
            Quantity quantity = std::abs(desired_delta);
            if (side == Side::buy) {
                quantity = (quantity / request.rules.buy_lot_size)
                    * request.rules.buy_lot_size;
                if (quantity == 0) {
                    continue;
                }
            }
            if (side == Side::sell && target_quantity == 0) {
                quantity = current;  // Full liquidation may include an odd lot.
            }
            auto order = Order{
                next_order_id(++order_sequence), instrument, side, quantity, 0, date,
                OrderStatus::pending, std::nullopt
            };
            journal(date, "ORDER_CREATED", order.order_id);
            still_pending.push_back(std::move(order));
        }
        journal(date, "DAILY_SNAPSHOT");
        ++completed_days;
        if (progress_observer_ != nullptr) {
            progress_observer_->on_progress({
                completed_days, trading_dates.size(), date, "daily_snapshot"
            });
        }
        pending = std::move(still_pending);
    }
    result.metrics = performance_.analyze(
        result.daily_accounts, result.fills, result.rejections.size(),
        result.orders.size() + pending.size(), request.initial_cash
    );
    result.orders.insert(result.orders.end(), pending.begin(), pending.end());
    result.ledger_entries.assign(ledger.entries().begin(), ledger.entries().end());
    return result;
}

}  // namespace quant::core
