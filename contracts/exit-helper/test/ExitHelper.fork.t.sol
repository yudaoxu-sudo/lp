// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {IERC721} from "@openzeppelin/contracts/token/ERC721/IERC721.sol";
import {ExitHelper} from "../src/ExitHelper.sol";

interface IMint {
    struct MintParams {
        address token0; address token1; uint24 fee;
        int24 tickLower; int24 tickUpper;
        uint256 amount0Desired; uint256 amount1Desired;
        uint256 amount0Min; uint256 amount1Min;
        address recipient; uint256 deadline;
    }
    function mint(MintParams calldata p) external payable returns (uint256 tokenId, uint128 liquidity, uint256 amount0, uint256 amount1);
}

contract ForkExitTest is Test {
    address constant MGR = 0x46A15B0b27311cedF172AB29E4f4766fbE7F4364;
    address constant ROUTER = 0x10ED43C718714eb63d5aA57B78B54704E256024E;
    address constant CAKE = 0x0E09FaBB73Bd3Ade0a17ECC321fD13a19e81cE82;
    address constant WBNB = 0xbb4CdB9CBd36B01bD1cBaEBF2De08d9173bc095c;

    function setUp() public {
        vm.createSelectFork(vm.envString("BSC_RPC"));
    }

    function test_forkFullExit() public {
        address whale = address(0xBEEF);
        deal(CAKE, whale, 10_000e18);
        deal(WBNB, whale, 100e18);
        vm.deal(whale, 10 ether);

        vm.startPrank(whale);
        IERC20(CAKE).approve(MGR, type(uint256).max);
        IERC20(WBNB).approve(MGR, type(uint256).max);

        (uint256 tokenId, uint128 liq,,) = IMint(MGR).mint(IMint.MintParams({
            token0: CAKE, token1: WBNB, fee: 2500,
            tickLower: -887200, tickUpper: 887200,
            amount0Desired: 100e18, amount1Desired: 1e18,
            amount0Min: 0, amount1Min: 0,
            recipient: whale, deadline: block.timestamp + 600
        }));
        assertGt(liq, 0);

        ExitHelper helper = new ExitHelper(whale, MGR, ROUTER);
        IERC721(MGR).approve(address(helper), tokenId);

        address[] memory path = new address[](2);
        path[0] = CAKE; path[1] = WBNB;
        uint16[3] memory bps = [uint16(5000), 3000, 2000];
        uint256[3] memory mins = [uint256(0), 0, 0];

        helper.exit(tokenId, liq, 0, 0, CAKE, WBNB, path, bps, mins, block.timestamp + 600);
        vm.stopPrank();

        assertGt(IERC20(WBNB).balanceOf(whale), 0);
        vm.expectRevert();
        IERC721(MGR).ownerOf(tokenId);
    }
}
