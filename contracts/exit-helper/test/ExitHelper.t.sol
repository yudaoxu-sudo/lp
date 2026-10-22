// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {ERC20} from "@openzeppelin/contracts/token/ERC20/ERC20.sol";
import {ERC721} from "@openzeppelin/contracts/token/ERC721/ERC721.sol";
import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import {Ownable} from "@openzeppelin/contracts/access/Ownable.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {IERC721Errors} from "@openzeppelin/contracts/interfaces/draft-IERC6093.sol";
import {ExitHelper, INonfungiblePositionManager, IPancakeRouter02} from "../src/ExitHelper.sol";

contract MockERC20 is ERC20 {
    address public taxedFrom;
    address public taxedTo;
    uint16 public taxBps;
    bool public zeroFirst;
    bool public stickyAllowance;

    constructor(string memory symbol_) ERC20(symbol_, symbol_) {}
    function mint(address to, uint256 amount) external { _mint(to, amount); }
    function setTax(address from, address to, uint16 bps) external {
        taxedFrom = from; taxedTo = to; taxBps = bps;
    }
    function setApprovalMode(bool zeroFirst_, bool sticky_) external {
        zeroFirst = zeroFirst_; stickyAllowance = sticky_;
    }
    // 测试夹具：模拟已有非零授权。
    function seedAllowance(address holder, address spender, uint256 amount) external {
        _approve(holder, spender, amount);
    }
    function approve(address spender, uint256 value) public override returns (bool) {
        require(!zeroFirst || value == 0 || allowance(msg.sender, spender) == 0, "ZERO_FIRST");
        return super.approve(spender, value);
    }
    function _spendAllowance(address holder, address spender, uint256 amount) internal override {
        if (!stickyAllowance) super._spendAllowance(holder, spender, amount);
        else require(allowance(holder, spender) >= amount, "ALLOWANCE");
    }
    function _update(address from, address to, uint256 value) internal override {
        uint256 fee;
        if (from != address(0) && to != address(0) && from == taxedFrom && to == taxedTo) {
            fee = value * taxBps / 10_000;
        }
        if (fee != 0) super._update(from, address(0), fee);
        super._update(from, to, value - fee);
    }
}

contract MockPositionManager is ERC721 {
    using SafeERC20 for IERC20;
    struct Position {
        uint128 liquidity;
        uint128 principal0;
        uint128 principal1;
        uint128 owed0;
        uint128 owed1;
    }
    MockERC20 public immutable token0;
    MockERC20 public immutable token1;
    mapping(uint256 => Position) public data;
    bool public roundDown;

    constructor(MockERC20 a, MockERC20 b) ERC721("Position", "POS") { token0 = a; token1 = b; }
    function mintPosition(uint256 id, address to, uint128 liquidity,
        uint128 principal0, uint128 principal1, uint128 fee0, uint128 fee1) external
    {
        _mint(to, id);
        data[id] = Position(liquidity, principal0, principal1, fee0, fee1);
        token0.mint(address(this), uint256(principal0) + fee0);
        token1.mint(address(this), uint256(principal1) + fee1);
    }
    function setRoundDown(bool value) external { roundDown = value; }
    function exists(uint256 id) external view returns (bool) { return _ownerOf(id) != address(0); }
    // 仅供测试观察底层状态；公开 ownerOf 对已销毁 NFT 应 revert。
    function rawOwnerOf(uint256 id) external view returns (address) { return _ownerOf(id); }
    function liquidityOf(uint256 id) external view returns (uint128) { return data[id].liquidity; }
    function positions(uint256 id) external view returns (
        uint96, address, address, address, uint24, int24, int24,
        uint128, uint256, uint256, uint128, uint128
    ) {
        Position memory p = data[id];
        return (0, getApproved(id), address(token0), address(token1), 2500, -100, 100,
            p.liquidity, 0, 0, p.owed0, p.owed1);
    }
    function _authorized(uint256 id) private view {
        require(_isAuthorized(ownerOf(id), msg.sender, id), "NFT_AUTH");
    }
    function decreaseLiquidity(INonfungiblePositionManager.DecreaseLiquidityParams calldata p)
        external payable returns (uint256 a0, uint256 a1)
    {
        _authorized(p.tokenId);
        require(block.timestamp <= p.deadline, "EXPIRED");
        Position storage s = data[p.tokenId];
        require(p.liquidity != 0 && p.liquidity <= s.liquidity, "LIQUIDITY");
        a0 = uint256(s.principal0) * p.liquidity / s.liquidity;
        a1 = uint256(s.principal1) * p.liquidity / s.liquidity;
        require(a0 >= p.amount0Min && a1 >= p.amount1Min, "DECREASE_MIN");
        s.liquidity -= p.liquidity;
        s.principal0 -= uint128(a0); s.principal1 -= uint128(a1);
        s.owed0 += uint128(a0); s.owed1 += uint128(a1);
    }
    function collect(INonfungiblePositionManager.CollectParams calldata p)
        external payable returns (uint256 a0, uint256 a1)
    {
        _authorized(p.tokenId);
        Position storage s = data[p.tokenId];
        a0 = s.owed0 < p.amount0Max ? s.owed0 : p.amount0Max;
        a1 = s.owed1 < p.amount1Max ? s.owed1 : p.amount1Max;
        s.owed0 -= uint128(a0); s.owed1 -= uint128(a1);
        // 模拟真实管理器：账面清零，返回池子实际支付的金额。
        if (roundDown && a0 != 0) --a0;
        if (a0 != 0) IERC20(address(token0)).safeTransfer(p.recipient, a0);
        if (a1 != 0) IERC20(address(token1)).safeTransfer(p.recipient, a1);
    }
    function burn(uint256 id) external payable {
        _authorized(id);
        Position memory p = data[id];
        require(p.liquidity == 0 && p.owed0 == 0 && p.owed1 == 0, "NOT_EMPTY");
        delete data[id];
        _burn(id);
    }
}

interface ISwapHook { function onSwap() external; }

contract MockRouter is IPancakeRouter02 {
    using SafeERC20 for IERC20;
    uint256[] public inputs;
    uint256[] public minimums;
    address public hook;
    uint8 public mode; // 1 少扣输入；2 虚报输出；3 忽略滑点；4 错误返回数组。
    error TooLittleReceived();

    function setHook(address value) external { hook = value; }
    function setMode(uint8 value) external { mode = value; }
    function calls() external view returns (uint256) { return inputs.length; }
    function swapExactTokensForTokens(uint256 amountIn, uint256 minimum,
        address[] calldata path, address to, uint256 deadline)
        external override returns (uint256[] memory amounts)
    {
        require(block.timestamp <= deadline, "EXPIRED");
        inputs.push(amountIn); minimums.push(minimum);
        uint256 output = amountIn * 2;
        if (mode != 3 && output < minimum) revert TooLittleReceived();
        IERC20(path[0]).safeTransferFrom(msg.sender, address(this), mode == 1 ? amountIn - 1 : amountIn);
        // 先真实扣款再回调，测试重入失败会连同扣款一起回滚。
        if (hook != address(0)) ISwapHook(hook).onSwap();
        IERC20(path[path.length - 1]).safeTransfer(to, output);
        amounts = new uint256[](mode == 4 ? 1 : path.length);
        amounts[0] = amountIn;
        if (mode != 4) amounts[path.length - 1] = output + (mode == 2 ? 1 : 0);
    }
}

contract ExitHelperTest is Test, ISwapHook {
    MockERC20 internal meme;
    MockERC20 internal usdt;
    MockPositionManager internal pm;
    MockRouter internal router;
    ExitHelper internal helper;
    uint128 internal constant LIQ = 1_000;
    uint256 internal constant TOTAL_IN = 1_010 ether;
    uint256 internal constant TOTAL_OUT = 105 ether;
    bytes32 internal initialState;

    event ExitExecuted(address indexed owner, uint256 indexed tokenId, address indexed router,
        address tokenIn, address tokenOut, uint128 liquidity, uint256 collected0,
        uint256 collected1, uint256 swappedIn, uint256 swappedOut, uint256 returnedIn, uint256 returnedOut);

    function setUp() public {
        vm.warp(1_000_000);
        meme = new MockERC20("MEME"); usdt = new MockERC20("USDT");
        pm = new MockPositionManager(meme, usdt);
        router = new MockRouter();
        helper = new ExitHelper(address(this), address(pm), address(router));
        pm.mintPosition(1, address(this), LIQ, 1_000 ether, 100 ether, 10 ether, 5 ether);
        pm.approve(address(helper), 1);
        usdt.mint(address(router), 1_000_000 ether);
        meme.mint(address(router), 1_000_000 ether);
        initialState = _state(1);
    }

    function _params() internal view returns (ExitHelper.ExitParams memory p) {
        p.tokenId = 1; p.liquidity = LIQ;
        p.amount0Min = 1_000 ether; p.amount1Min = 100 ether;
        p.tokenIn = address(meme); p.tokenOut = address(usdt);
        p.path = new address[](2); p.path[0] = address(meme); p.path[1] = address(usdt);
        p.trancheBps = [uint16(5_000), 3_000, 2_000];
        p.minOut = [uint256(1_010 ether), 606 ether, 404 ether];
        p.deadline = block.timestamp + 300;
    }
    function _execute(ExitHelper.ExitParams memory p) internal {
        helper.exit(p.tokenId, p.liquidity, p.amount0Min, p.amount1Min,
            p.tokenIn, p.tokenOut, p.path, p.trancheBps, p.minOut, p.deadline);
    }
    // 同时比较 NFT、仓位本金/手续费、四方两币余额、供应量和授权。
    function _state(uint256 id) internal view returns (bytes32) {
        (uint128 l, uint128 p0, uint128 p1, uint128 f0, uint128 f1) = pm.data(id);
        bytes32 nft = keccak256(abi.encode(pm.ownerOf(id), pm.getApproved(id),
            pm.isApprovedForAll(address(this), address(helper)), pm.balanceOf(address(this)),
            l, p0, p1, f0, f1));
        bytes32 balances = keccak256(abi.encode(
            meme.balanceOf(address(this)), usdt.balanceOf(address(this)),
            meme.balanceOf(address(helper)), usdt.balanceOf(address(helper)),
            meme.balanceOf(address(pm)), usdt.balanceOf(address(pm)),
            meme.balanceOf(address(router)), usdt.balanceOf(address(router))));
        return keccak256(abi.encode(nft, balances, meme.totalSupply(), usdt.totalSupply(),
            meme.allowance(address(helper), address(router)),
            usdt.allowance(address(helper), address(router)), router.calls()));
    }
    function _unchanged() internal view {
        assertEq(_state(1), initialState, "EXIT_STATE_CHANGED_AFTER_REVERT");
    }

    function testExitAndEvent() public {
        ExitHelper.ExitParams memory p = _params();
        vm.expectEmit(true, true, true, true, address(helper));
        emit ExitExecuted(address(this), 1, address(router), address(meme), address(usdt),
            LIQ, TOTAL_IN, TOTAL_OUT, TOTAL_IN, TOTAL_IN * 2, 0, TOTAL_OUT + TOTAL_IN * 2);
        _execute(p);
        assertEq(usdt.balanceOf(address(this)), TOTAL_OUT + TOTAL_IN * 2);
        assertEq(meme.balanceOf(address(this)), 0);
        assertEq(meme.balanceOf(address(helper)), 0);
        assertEq(usdt.balanceOf(address(helper)), 0);
        assertEq(meme.allowance(address(helper), address(router)), 0);
        assertFalse(pm.exists(1));
    }
    function testThreeTranchesAndMinimums() public {
        _execute(_params());
        assertEq(router.calls(), 3);
        assertEq(router.inputs(0), 505 ether);
        assertEq(router.inputs(1), 303 ether);
        assertEq(router.inputs(2), 202 ether);
        assertEq(router.minimums(0), 1_010 ether);
        assertEq(router.minimums(1), 606 ether);
        assertEq(router.minimums(2), 404 ether);
    }
    function testThirdTrancheSlippageRollsBackEverything() public {
        ExitHelper.ExitParams memory p = _params(); ++p.minOut[2];
        vm.expectRevert(MockRouter.TooLittleReceived.selector);
        _execute(p); _unchanged();
    }
    function testDecreaseSlippageReverts() public {
        ExitHelper.ExitParams memory p = _params(); ++p.amount0Min;
        vm.expectRevert(bytes("DECREASE_MIN")); _execute(p); _unchanged();
    }
    function testNonOwnerReverts() public {
        ExitHelper.ExitParams memory p = _params();
        vm.prank(address(0xBAD));
        vm.expectRevert(abi.encodeWithSelector(Ownable.OwnableUnauthorizedAccount.selector, address(0xBAD)));
        _execute(p); _unchanged();
    }
    function testPauseAndResume() public {
        ExitHelper.ExitParams memory p = _params(); helper.pause();
        vm.expectRevert(Pausable.EnforcedPause.selector); _execute(p); _unchanged();
        helper.unpause(); _execute(p); assertFalse(pm.exists(1));
    }
    // 回调经过真正的 owner，确保命中重入锁，而不是仅被 onlyOwner 拦截。
    function onSwap() external override {
        require(msg.sender == address(router), "HOOK"); _execute(_params());
    }
    function testOwnerCallbackReentrancyReverts() public {
        router.setHook(address(this));
        vm.expectRevert(ReentrancyGuard.ReentrancyGuardReentrantCall.selector);
        _execute(_params()); _unchanged();
    }
    function testExistingBalancesReturnedWithoutBeingSwapped() public {
        meme.mint(address(helper), 7 ether); usdt.mint(address(helper), 11 ether);
        _execute(_params());
        assertEq(meme.balanceOf(address(this)), 7 ether);
        assertEq(usdt.balanceOf(address(this)), TOTAL_OUT + TOTAL_IN * 2 + 11 ether);
        assertEq(router.inputs(0) + router.inputs(1) + router.inputs(2), TOTAL_IN);
        assertEq(meme.balanceOf(address(helper)), 0); assertEq(usdt.balanceOf(address(helper)), 0);
    }
    function testOperatorApproval() public {
        pm.approve(address(0), 1); pm.setApprovalForAll(address(helper), true);
        _execute(_params()); assertFalse(pm.exists(1));
    }
    function testMissingApprovalReverts() public {
        pm.approve(address(0), 1);
        assertFalse(pm.isApprovedForAll(address(this), address(helper)));
        bytes32 beforeState = _state(1);
        vm.expectRevert(ExitHelper.NotApproved.selector); _execute(_params());
        assertEq(_state(1), beforeState);
    }
    function testWrongNftOwnerReverts() public {
        pm.transferFrom(address(this), address(0xBEEF), 1);
        vm.expectRevert(ExitHelper.NotPositionOwner.selector); _execute(_params());
    }
    function testPartialExitReverts() public {
        ExitHelper.ExitParams memory p = _params(); --p.liquidity;
        vm.expectRevert(ExitHelper.FullLiquidityRequired.selector); _execute(p); _unchanged();
    }
    function testZeroLiquidityArgumentReverts() public {
        ExitHelper.ExitParams memory p = _params(); p.liquidity = 0;
        vm.expectRevert(ExitHelper.FullLiquidityRequired.selector); _execute(p); _unchanged();
    }
    function testEmptyPositionReverts() public {
        // 真实链上允许保留 liquidity=0 且仍有待领取费用的 NFT。
        pm.mintPosition(2, address(this), 0, 0, 0, 3 ether, 5 ether);
        pm.approve(address(helper), 2);
        ExitHelper.ExitParams memory p = _params(); p.tokenId = 2; p.liquidity = 0;
        bytes32 beforeState = _state(2);
        vm.expectRevert(ExitHelper.FullLiquidityRequired.selector); _execute(p);
        assertEq(_state(2), beforeState);
    }
    function testBurnClearsOwnerAndOwnerOfReverts() public {
        _execute(_params());
        assertEq(pm.rawOwnerOf(1), address(0));
        assertEq(pm.balanceOf(address(this)), 0);
        assertFalse(pm.exists(1));
        vm.expectRevert(abi.encodeWithSelector(IERC721Errors.ERC721NonexistentToken.selector, 1));
        pm.ownerOf(1);
    }
    function testDeploymentDefaults() public view {
        assertEq(address(helper.positionManager()), address(pm));
        assertEq(helper.owner(), address(this));
        assertEq(helper.pendingOwner(), address(0));
        assertEq(helper.router(), address(router));
        assertTrue(helper.allowedRouters(address(router)));
        assertFalse(helper.allowedRouters(address(0xBAD)));
        assertFalse(helper.paused());
    }
    function testDeadlineReverts() public {
        ExitHelper.ExitParams memory p = _params(); p.deadline = block.timestamp - 1;
        vm.expectRevert(ExitHelper.Expired.selector); _execute(p); _unchanged();
    }
    function testDeadlineEqualityAccepted() public {
        ExitHelper.ExitParams memory p = _params(); p.deadline = block.timestamp; _execute(p);
    }
    function testWrongTokensRevert() public {
        ExitHelper.ExitParams memory p = _params(); p.tokenOut = address(meme);
        vm.expectRevert(ExitHelper.InvalidTokens.selector); _execute(p); _unchanged();
    }
    function testWrongPathReverts() public {
        ExitHelper.ExitParams memory p = _params(); p.path[1] = address(meme);
        vm.expectRevert(ExitHelper.InvalidPath.selector); _execute(p); _unchanged();
    }
    function testRepeatedPathReverts() public {
        ExitHelper.ExitParams memory p = _params(); p.path = new address[](3);
        p.path[0] = address(meme); p.path[1] = address(meme); p.path[2] = address(usdt);
        vm.expectRevert(ExitHelper.InvalidPath.selector); _execute(p);
    }
    function testWrongTrancheSumReverts() public {
        ExitHelper.ExitParams memory p = _params(); ++p.trancheBps[2];
        vm.expectRevert(ExitHelper.InvalidTranches.selector); _execute(p); _unchanged();
    }
    function testRevokedRouterReverts() public {
        helper.setRouterAllowed(address(router), false);
        vm.expectRevert(ExitHelper.RouterNotAllowed.selector); _execute(_params()); _unchanged();
    }
    function testRouterMustBeWhitelisted() public {
        MockRouter other = new MockRouter();
        vm.expectRevert(ExitHelper.RouterNotAllowed.selector); helper.setRouter(address(other));
        helper.setRouterAllowed(address(other), true); helper.setRouter(address(other));
        usdt.mint(address(other), 10_000 ether); _execute(_params());
        assertEq(other.calls(), 3); assertEq(router.calls(), 0);
        assertEq(meme.allowance(address(helper), address(other)), 0);
    }
    function testForceApproveAndExplicitZeroing() public {
        meme.setApprovalMode(true, true);
        meme.seedAllowance(address(helper), address(router), 123);
        _execute(_params());
        assertEq(meme.allowance(address(helper), address(router)), 0);
        assertEq(router.calls(), 3);
    }
    function testCollectInputTaxReverts() public {
        meme.setTax(address(pm), address(helper), 100);
        vm.expectRevert(abi.encodeWithSelector(ExitHelper.BalanceMismatch.selector, address(meme)));
        _execute(_params()); _unchanged();
    }
    function testCollectOutputTaxReverts() public {
        usdt.setTax(address(pm), address(helper), 100);
        vm.expectRevert(abi.encodeWithSelector(ExitHelper.BalanceMismatch.selector, address(usdt)));
        _execute(_params()); _unchanged();
    }
    function testSwapOutputTaxReverts() public {
        usdt.setTax(address(router), address(helper), 100);
        vm.expectRevert(abi.encodeWithSelector(ExitHelper.BalanceMismatch.selector, address(usdt)));
        _execute(_params()); _unchanged();
    }
    function testOwnerPayoutTaxRevertsIncludingBurn() public {
        usdt.setTax(address(helper), address(this), 100);
        vm.expectRevert(abi.encodeWithSelector(ExitHelper.BalanceMismatch.selector, address(usdt)));
        _execute(_params()); _unchanged();
    }
    function testRouterUnderSpendReverts() public {
        router.setMode(1);
        vm.expectRevert(abi.encodeWithSelector(ExitHelper.BalanceMismatch.selector, address(meme)));
        _execute(_params()); _unchanged();
    }
    function testRouterFalseReportReverts() public {
        router.setMode(2);
        vm.expectRevert(abi.encodeWithSelector(ExitHelper.BalanceMismatch.selector, address(usdt)));
        _execute(_params()); _unchanged();
    }
    function testHelperChecksMinimumEvenIfRouterDoesNot() public {
        ExitHelper.ExitParams memory p = _params(); ++p.minOut[0]; router.setMode(3);
        vm.expectRevert(abi.encodeWithSelector(ExitHelper.Slippage.selector, 1_010 ether, 1_010 ether + 1));
        _execute(p); _unchanged();
    }
    function testMalformedRouterResultReverts() public {
        router.setMode(4);
        vm.expectRevert(ExitHelper.InvalidRouterResult.selector); _execute(_params()); _unchanged();
    }
    function testCollectRoundingUsesActualReturn() public {
        pm.setRoundDown(true);
        ExitHelper.ExitParams memory p = _params(); p.minOut = [uint256(0), 0, 0];
        _execute(p);
        assertEq(usdt.balanceOf(address(this)), TOTAL_OUT + (TOTAL_IN - 1) * 2);
        assertFalse(pm.exists(1));
    }
    function testReverseTokenDirection() public {
        ExitHelper.ExitParams memory p = _params();
        p.tokenIn = address(usdt); p.tokenOut = address(meme);
        p.path[0] = address(usdt); p.path[1] = address(meme);
        p.minOut = [uint256(105 ether), 63 ether, 42 ether]; _execute(p);
        assertEq(meme.balanceOf(address(this)), TOTAL_IN + TOTAL_OUT * 2);
        assertEq(usdt.balanceOf(address(this)), 0);
    }
    function testRoundingDustGoesToLastNonzeroTranche() public {
        pm.mintPosition(2, address(this), LIQ, 101, 0, 0, 0); pm.approve(address(helper), 2);
        ExitHelper.ExitParams memory p = _params(); p.tokenId = 2;
        p.amount0Min = 0; p.amount1Min = 0;
        p.trancheBps = [uint16(3_333), 6_667, 0]; p.minOut = [uint256(66), 136, 0];
        _execute(p);
        assertEq(router.calls(), 2); assertEq(router.inputs(0), 33); assertEq(router.inputs(1), 68);
        assertEq(usdt.balanceOf(address(this)), 202);
    }
    function testZeroInputCollectOnly() public {
        pm.mintPosition(2, address(this), LIQ, 0, 10 ether, 0, 0); pm.approve(address(helper), 2);
        ExitHelper.ExitParams memory p = _params(); p.tokenId = 2;
        p.amount0Min = 0; p.amount1Min = 0; p.minOut = [uint256(0), 0, 0];
        _execute(p);
        assertEq(router.calls(), 0); assertEq(usdt.balanceOf(address(this)), 10 ether);
        assertFalse(pm.exists(2));
    }
    function testZeroTrancheCannotSilentlyIgnoreMinimum() public {
        ExitHelper.ExitParams memory p = _params(); p.trancheBps = [uint16(10_000), 0, 0];
        vm.expectRevert(ExitHelper.EmptyTrancheWithMinOut.selector); _execute(p); _unchanged();
    }
    function testTwoStepOwnership() public {
        address next = address(0xBEEF); helper.transferOwnership(next);
        assertEq(helper.owner(), address(this)); assertEq(helper.pendingOwner(), next);
        vm.prank(next); helper.acceptOwnership(); assertEq(helper.owner(), next);
    }
    function testFuzzTranchesConserveInput(uint16 first, uint16 second, uint128 rawAmount) public {
        uint16 a = uint16(bound(first, 0, 10_000));
        uint16 b = uint16(bound(second, 0, 10_000 - a));
        uint128 amount = uint128(bound(rawAmount, 1, 100_000 ether));
        pm.mintPosition(2, address(this), LIQ, amount, 0, 0, 0); pm.approve(address(helper), 2);
        ExitHelper.ExitParams memory p = _params(); p.tokenId = 2;
        p.amount0Min = 0; p.amount1Min = 0;
        p.trancheBps = [a, b, uint16(10_000 - a - b)]; p.minOut = [uint256(0), 0, 0];
        _execute(p);
        uint256 sum; for (uint256 i; i < router.calls(); ++i) sum += router.inputs(i);
        assertEq(sum, amount); assertEq(usdt.balanceOf(address(this)), uint256(amount) * 2);
        assertEq(meme.balanceOf(address(helper)), 0);
        assertEq(meme.allowance(address(helper), address(router)), 0);
    }
}
