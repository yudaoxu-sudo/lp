// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import {Ownable} from "@openzeppelin/contracts/access/Ownable.sol";
import {Ownable2Step} from "@openzeppelin/contracts/access/Ownable2Step.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {Math} from "@openzeppelin/contracts/utils/math/Math.sol";

interface INonfungiblePositionManager {
    struct DecreaseLiquidityParams {
        uint256 tokenId;
        uint128 liquidity;
        uint256 amount0Min;
        uint256 amount1Min;
        uint256 deadline;
    }

    struct CollectParams {
        uint256 tokenId;
        address recipient;
        uint128 amount0Max;
        uint128 amount1Max;
    }

    // 必须补充此只读接口：不能相信调用者自报的币种和流动性。
    function positions(uint256 tokenId) external view returns (
        uint96 nonce, address operator, address token0, address token1,
        uint24 fee, int24 tickLower, int24 tickUpper, uint128 liquidity,
        uint256 feeGrowthInside0LastX128, uint256 feeGrowthInside1LastX128,
        uint128 tokensOwed0, uint128 tokensOwed1
    );

    function decreaseLiquidity(DecreaseLiquidityParams calldata params)
        external payable returns (uint256 amount0, uint256 amount1);

    function collect(CollectParams calldata params)
        external payable returns (uint256 amount0, uint256 amount1);

    function ownerOf(uint256 tokenId) external view returns (address);
    function getApproved(uint256 tokenId) external view returns (address);

    function isApprovedForAll(address owner, address operator)
        external view returns (bool);

    function burn(uint256 tokenId) external payable;
}

interface IPancakeRouter02 {
    function swapExactTokensForTokens(
        uint256 amountIn,
        uint256 amountOutMin,
        address[] calldata path,
        address to,
        uint256 deadline
    ) external returns (uint256[] memory amounts);
}

/// @notice 单钱包专用：owner 必须同时持有 NFT；只支持普通 ERC20。
/// @dev 三批发生在同一交易中，不是跨时间分批；没有任意调用入口。
contract ExitHelper is Ownable2Step, ReentrancyGuard, Pausable {
    using SafeERC20 for IERC20;

    uint256 public constant BPS = 10_000;

    INonfungiblePositionManager public immutable positionManager;
    address public router;
    mapping(address => bool) public allowedRouters;

    struct ExitParams {
        uint256 tokenId;
        uint128 liquidity;
        uint256 amount0Min;
        uint256 amount1Min;
        address tokenIn;
        address tokenOut;
        address[] path;
        uint16[3] trancheBps;
        uint256[3] minOut;
        uint256 deadline;
    }

    struct Position {
        address token0;
        address token1;
        uint128 liquidity;
        uint128 owed0;
        uint128 owed1;
    }

    error InvalidAddress();
    error RouterNotAllowed();
    error Expired();
    error NotPositionOwner();
    error NotApproved();
    error FullLiquidityRequired();
    error InvalidTokens();
    error InvalidPath();
    error InvalidTranches();
    error EmptyTrancheWithMinOut();
    error BalanceMismatch(address token);
    error InvalidRouterResult();
    error Slippage(uint256 actual, uint256 minimum);
    error AllowanceNotCleared();
    error PositionNotEmpty();
    error RenounceDisabled();

    event RouterAllowlistUpdated(address indexed router, bool allowed);
    event RouterUpdated(
        address indexed previousRouter,
        address indexed newRouter
    );

    event ExitExecuted(
        address indexed owner,
        uint256 indexed tokenId,
        address indexed router,
        address tokenIn,
        address tokenOut,
        uint128 liquidity,
        uint256 collected0,
        uint256 collected1,
        uint256 swappedIn,
        uint256 swappedOut,
        uint256 returnedIn,
        uint256 returnedOut
    );

    constructor(
        address initialOwner,
        address manager,
        address initialRouter
    ) Ownable(initialOwner) {
        if (
            manager.code.length == 0 ||
            initialRouter.code.length == 0
        ) revert InvalidAddress();

        positionManager = INonfungiblePositionManager(manager);
        allowedRouters[initialRouter] = true;
        router = initialRouter;

        emit RouterAllowlistUpdated(initialRouter, true);
        emit RouterUpdated(address(0), initialRouter);
    }

    function setRouterAllowed(address candidate, bool allowed)
        external onlyOwner nonReentrant
    {
        if (
            candidate == address(0) ||
            (allowed && candidate.code.length == 0)
        ) revert InvalidAddress();

        allowedRouters[candidate] = allowed;
        emit RouterAllowlistUpdated(candidate, allowed);
    }

    function setRouter(address candidate)
        external onlyOwner nonReentrant
    {
        if (!allowedRouters[candidate]) revert RouterNotAllowed();
        if (candidate.code.length == 0) revert InvalidAddress();

        emit RouterUpdated(router, candidate);
        router = candidate;
    }

    function pause() external onlyOwner nonReentrant {
        _pause();
    }

    function unpause() external onlyOwner nonReentrant {
        _unpause();
    }

    // 禁止外部回调在退出中改变所有权；保留两步转移。
    function transferOwnership(address newOwner)
        public override onlyOwner nonReentrant
    {
        if (newOwner == address(this)) revert InvalidAddress();
        super.transferOwnership(newOwner);
    }

    function acceptOwnership() public override nonReentrant {
        super.acceptOwnership();
    }

    function renounceOwnership() public view override onlyOwner {
        revert RenounceDisabled();
    }

    function exit(
        uint256 tokenId,
        uint128 liquidity,
        uint256 amount0Min,
        uint256 amount1Min,
        address tokenIn,
        address tokenOut,
        address[] calldata path,
        uint16[3] calldata trancheBps,
        uint256[3] calldata minOut,
        uint256 deadline
    ) external onlyOwner nonReentrant whenNotPaused {
        _exit(
            ExitParams(
                tokenId,
                liquidity,
                amount0Min,
                amount1Min,
                tokenIn,
                tokenOut,
                path,
                trancheBps,
                minOut,
                deadline
            )
        );
    }

    function _exit(ExitParams memory p) private {
        address recipient = owner();
        address activeRouter = router;

        if (block.timestamp > p.deadline) revert Expired();
        if (!allowedRouters[activeRouter]) revert RouterNotAllowed();

        if (positionManager.ownerOf(p.tokenId) != recipient) {
            revert NotPositionOwner();
        }

        if (
            positionManager.getApproved(p.tokenId) != address(this) &&
            !positionManager.isApprovedForAll(recipient, address(this))
        ) revert NotApproved();

        Position memory pos = _position(p.tokenId);

        if (
            p.liquidity == 0 ||
            p.liquidity != pos.liquidity
        ) revert FullLiquidityRequired();

        if (
            p.tokenIn == p.tokenOut ||
            !(
                (p.tokenIn == pos.token0 && p.tokenOut == pos.token1) ||
                (p.tokenIn == pos.token1 && p.tokenOut == pos.token0)
            )
        ) revert InvalidTokens();

        uint256 lastTranche = _validateRouteAndTranches(p);

        positionManager.decreaseLiquidity(
            INonfungiblePositionManager.DecreaseLiquidityParams({
                tokenId: p.tokenId,
                liquidity: p.liquidity,
                amount0Min: p.amount0Min,
                amount1Min: p.amount1Min,
                deadline: p.deadline
            })
        );

        (uint256 collected0, uint256 collected1) =
            _collect(p.tokenId, pos);

        uint256 collectedIn =
            p.tokenIn == pos.token0 ? collected0 : collected1;

        uint256 swappedOut =
            _swapTranches(p, activeRouter, collectedIn, lastTranche);

        Position memory empty = _position(p.tokenId);

        if (
            empty.liquidity != 0 ||
            empty.owed0 != 0 ||
            empty.owed1 != 0
        ) revert PositionNotEmpty();

        // 流动性和未领取余额均为零时销毁；后续失败仍会恢复 NFT。
        positionManager.burn(p.tokenId);

        // 仅交换本次 collect 的 tokenIn。
        // 历史余额及两种币的余款全部归 owner。
        uint256 returnedIn =
            _returnAll(IERC20(p.tokenIn), recipient);
        uint256 returnedOut =
            _returnAll(IERC20(p.tokenOut), recipient);

        if (IERC20(p.tokenIn).balanceOf(address(this)) != 0) {
            revert BalanceMismatch(p.tokenIn);
        }
        if (IERC20(p.tokenOut).balanceOf(address(this)) != 0) {
            revert BalanceMismatch(p.tokenOut);
        }

        emit ExitExecuted(
            recipient,
            p.tokenId,
            activeRouter,
            p.tokenIn,
            p.tokenOut,
            p.liquidity,
            collected0,
            collected1,
            collectedIn,
            swappedOut,
            returnedIn,
            returnedOut
        );
    }

    function _position(uint256 id)
        private view returns (Position memory p)
    {
        (
            ,,
            p.token0,
            p.token1,
            ,,,
            p.liquidity,
            ,,
            p.owed0,
            p.owed1
        ) = positionManager.positions(id);
    }

    function _validateRouteAndTranches(ExitParams memory p)
        private view returns (uint256 last)
    {
        uint256 length = p.path.length;

        if (
            length < 2 ||
            p.path[0] != p.tokenIn ||
            p.path[length - 1] != p.tokenOut
        ) revert InvalidPath();

        for (uint256 i; i < length; ++i) {
            if (p.path[i].code.length == 0) revert InvalidPath();

            for (uint256 j; j < i; ++j) {
                if (p.path[i] == p.path[j]) revert InvalidPath();
            }
        }

        uint256 sum;

        for (uint256 i; i < 3; ++i) {
            sum += p.trancheBps[i];
            if (p.trancheBps[i] != 0) last = i;
        }

        if (sum != BPS) revert InvalidTranches();
    }

    function _collect(uint256 id, Position memory pos)
        private returns (uint256 a0, uint256 a1)
    {
        uint256 before0 =
            IERC20(pos.token0).balanceOf(address(this));
        uint256 before1 =
            IERC20(pos.token1).balanceOf(address(this));

        (a0, a1) = positionManager.collect(
            INonfungiblePositionManager.CollectParams({
                tokenId: id,
                recipient: address(this),
                amount0Max: type(uint128).max,
                amount1Max: type(uint128).max
            })
        );

        _checkIncrease(
            IERC20(pos.token0), before0, a0, address(this)
        );
        _checkIncrease(
            IERC20(pos.token1), before1, a1, address(this)
        );
    }

    function _swapTranches(
        ExitParams memory p,
        address activeRouter,
        uint256 total,
        uint256 last
    ) private returns (uint256 totalOut) {
        uint256 spent;

        // 即使没有可交换余额，也撤销可能残留的授权。
        _clearAllowance(IERC20(p.tokenIn), activeRouter);

        for (uint256 i; i < 3; ++i) {
            // 尾差归最后一个非零比例批次。
            // 零比例不会意外交换尾差。
            uint256 amount = i == last
                ? total - spent
                : Math.mulDiv(total, p.trancheBps[i], BPS);

            if (amount == 0) {
                if (p.minOut[i] != 0) {
                    revert EmptyTrancheWithMinOut();
                }
                continue;
            }

            spent += amount;

            totalOut += _swapOne(
                p, activeRouter, amount, p.minOut[i]
            );
        }
    }

    function _swapOne(
        ExitParams memory p,
        address activeRouter,
        uint256 amount,
        uint256 minimum
    ) private returns (uint256 received) {
        IERC20 input = IERC20(p.tokenIn);
        IERC20 output = IERC20(p.tokenOut);

        uint256 beforeIn = input.balanceOf(address(this));
        uint256 beforeOut = output.balanceOf(address(this));

        input.forceApprove(activeRouter, amount);

        uint256[] memory amounts =
            IPancakeRouter02(activeRouter).swapExactTokensForTokens(
                amount,
                minimum,
                p.path,
                address(this),
                p.deadline
            );

        _clearAllowance(input, activeRouter);

        if (
            amounts.length != p.path.length ||
            amounts[0] != amount
        ) revert InvalidRouterResult();

        uint256 afterIn = input.balanceOf(address(this));

        if (
            afterIn > beforeIn ||
            beforeIn - afterIn != amount
        ) revert BalanceMismatch(p.tokenIn);

        received = amounts[amounts.length - 1];

        _checkIncrease(
            output, beforeOut, received, address(this)
        );

        if (received < minimum) {
            revert Slippage(received, minimum);
        }
    }

    function _clearAllowance(IERC20 token, address spender) private {
        token.forceApprove(spender, 0);

        if (token.allowance(address(this), spender) != 0) {
            revert AllowanceNotCleared();
        }
    }

    function _returnAll(IERC20 token, address recipient)
        private returns (uint256 amount)
    {
        amount = token.balanceOf(address(this));
        if (amount == 0) return 0;

        uint256 beforeRecipient = token.balanceOf(recipient);

        token.safeTransfer(recipient, amount);

        _checkIncrease(
            token, beforeRecipient, amount, recipient
        );

        if (token.balanceOf(address(this)) != 0) {
            revert BalanceMismatch(address(token));
        }
    }

    function _checkIncrease(
        IERC20 token,
        uint256 beforeBalance,
        uint256 expected,
        address account
    ) private view {
        uint256 afterBalance = token.balanceOf(account);

        if (
            afterBalance < beforeBalance ||
            afterBalance - beforeBalance != expected
        ) revert BalanceMismatch(address(token));
    }
}