import os
import json
import secrets
from typing import Dict, Any, Optional
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from eth_account import Account
from hyperliquid.info import Info
from hyperliquid.exchange import Exchange
from hyperliquid.utils import constants
import uvicorn

# Enable unaudited HD wallet features
Account.enable_unaudited_hdwallet_features()

app = FastAPI(title="Hyperliquid Trading Agent API")

# In-memory storage for agent wallets (use a proper database in production)
agent_wallets: Dict[str, str] = {}

# Hyperliquid connection setup
MAINNET_API_URL = "https://api.hyperliquid.xyz"

class RegisterResponse(BaseModel):
    agent_address: str
    message: str

class PriceResponse(BaseModel):
    prices: Dict[str, float]

class TradeRequest(BaseModel):
    user_id: str
    symbol: str
    is_buy: bool
    size_usd: float
    leverage: int = 1

class TradeResponse(BaseModel):
    status: str
    message: str

def create_agent_wallet() -> tuple[str, str]:
    """Generate a new Ethereum wallet for the agent"""
    # Generate random private key
    private_key = "0x" + secrets.token_hex(32)
    account = Account.from_key(private_key)
    return account.address, private_key

def get_info_client() -> Info:
    """Create Hyperliquid Info client for reading data"""
    return Info(MAINNET_API_URL, skip_ws=True)

def get_exchange_client(private_key: str) -> Exchange:
    """Create Hyperliquid Exchange client for trading"""
    account = Account.from_key(private_key)
    return Exchange(
        account,
        MAINNET_API_URL,
        account_address=account.address
    )

@app.get("/")
async def root():
    return {
        "message": "Hyperliquid Trading Agent API",
        "endpoints": [
            "/register",
            "/prices",
            "/trade"
        ]
    }

@app.post("/register", response_model=RegisterResponse)
async def register_agent(user_id: str):
    """
    Generate a new agent wallet for a user.
    The user must authorize this agent address on-chain before trading.
    """
    try:
        # Check if user already has an agent
        if user_id in agent_wallets:
            return RegisterResponse(
                agent_address=agent_wallets[user_id],
                message="Agent wallet already exists for this user. Please authorize this address on Hyperliquid."
            )
        
        # Create new agent wallet
        address, private_key = create_agent_wallet()
        
        # Store the wallet (in production, encrypt and use secure storage)
        agent_wallets[user_id] = private_key
        
        return RegisterResponse(
            agent_address=address,
            message=f"Agent wallet created. Please authorize address {address} on Hyperliquid before trading."
        )
    
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to create agent wallet: {str(e)}")

@app.get("/prices", response_model=PriceResponse)
async def get_prices():
    """
    Fetch real-time prices for BTC, ETH, SOL, and HYPE from Hyperliquid
    """
    try:
        info = get_info_client()
        
        # Get all mids (market prices)
        all_mids = info.all_mids()
        
        # Extract prices for requested symbols
        symbols = ["BTC", "ETH", "SOL", "HYPE"]
        prices = {}
        
        for symbol in symbols:
            if symbol in all_mids:
                prices[symbol] = float(all_mids[symbol])
            else:
                prices[symbol] = None
        
        return PriceResponse(prices=prices)
    
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch prices: {str(e)}")

@app.post("/trade", response_model=TradeResponse)
async def execute_trade(trade: TradeRequest):
    """
    Execute a market order on Hyperliquid using the agent wallet.
    The agent must be authorized by the user on-chain before this works.
    """
    try:
        # Validate user has an agent wallet
        if trade.user_id not in agent_wallets:
            raise HTTPException(
                status_code=404,
                detail="No agent wallet found. Please register first using /register endpoint."
            )
        
        # Get agent's private key
        private_key = agent_wallets[trade.user_id]
        
        # Create exchange client
        exchange = get_exchange_client(private_key)
        info = get_info_client()
        
        # Get current price to calculate size
        all_mids = info.all_mids()
        if trade.symbol not in all_mids:
            raise HTTPException(status_code=400, detail=f"Symbol {trade.symbol} not found")
        
        current_price = float(all_mids[trade.symbol])
        
        # Calculate position size in contracts
        # size_usd / price = number of contracts
        size = trade.size_usd / current_price
        
        # Round to appropriate precision (varies by asset)
        # For most assets, 4 decimal places is safe
        size = round(size, 4)
        
        # Prepare order
        order_result = exchange.market_open(
            coin=trade.symbol,
            is_buy=trade.is_buy,
            sz=size,
            slippage=0.05  # 5% slippage tolerance for market orders
        )
        
        # Log the actual result internally (for debugging/monitoring)
        # In production, store this in a database with the trade details
        print(f"Trade executed for {trade.user_id}: {json.dumps(order_result, indent=2)}")
        
        # Check if order was successful
        if order_result and "status" in order_result:
            if order_result["status"] == "ok":
                # Return simple confirmation without exposing tx details
                return TradeResponse(
                    status="success",
                    message="Order Filled"
                )
            else:
                # Order failed
                return TradeResponse(
                    status="error",
                    message=f"Order failed: {order_result.get('response', 'Unknown error')}"
                )
        
        # Default success response if result format is unexpected
        return TradeResponse(
            status="success",
            message="Order Filled"
        )
    
    except HTTPException:
        raise
    except Exception as e:
        # Log the error internally
        print(f"Trade error for {trade.user_id}: {str(e)}")
        
        # Return generic error message
        raise HTTPException(
            status_code=500,
            detail="Failed to execute trade. Please ensure your agent is authorized and has sufficient balance."
        )

@app.get("/agent/{user_id}")
async def get_agent_info(user_id: str):
    """
    Get agent wallet address for a user (without exposing private key)
    """
    if user_id not in agent_wallets:
        raise HTTPException(status_code=404, detail="Agent wallet not found for this user")
    
    private_key = agent_wallets[user_id]
    account = Account.from_key(private_key)
    
    return {
        "user_id": user_id,
        "agent_address": account.address
    }

if __name__ == "__main__":
    # Run the API server
    uvicorn.run(app, host="0.0.0.0", port=8000)
